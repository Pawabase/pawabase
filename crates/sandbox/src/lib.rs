//! Spin, inside our own program: every call of a function gets a sandbox of its own, made for that call and thrown away after it.
//!
//! One component (`runner.wasm`) runs every function. A call brings the function's code with it, so deploying needs no restart and one function never
//! sees another's code or values. What a function asks of the project (`http://pawabase.internal/...`) never touches the network: [`Host`] answers it here.

use std::{path::{Path, PathBuf}, sync::Arc, time::Duration};

use anyhow::{Context, Result, anyhow};
use bytes::Bytes;
use http_body_util::{BodyExt, Full, Limited};
use spin_app::App;
use spin_core::{Component, EngineBuilder};
use spin_factor_otel::OtelFactor;
use spin_factor_outbound_http::{
    OutboundHttpFactor,
    intercept::{InterceptOutcome, InterceptRequest, OutboundHttpInterceptor},
};
use spin_factor_outbound_networking::{OutboundNetworkingFactor, runtime_config::RuntimeConfig as Networking};
use spin_factor_variables::VariablesFactor;
use spin_factor_wasi::{DummyFilesMounter, WasiFactor};
use spin_factors::RuntimeFactors;
use spin_factors_executor::{ComponentLoader, FactorsExecutor, FactorsExecutorApp, TriggerDependenciesComposer};
use tokio::sync::{OwnedSemaphorePermit, Semaphore, oneshot};
use wasmtime::{Enabled, InstanceAllocationStrategy, PoolingAllocationConfig};
use wasmtime_wasi_http::p2::{HttpResult, bindings::{ProxyIndices, http::types::{ErrorCode, Scheme}}};

/// Where a function finds the project. Requests to it are answered by [`Host`].
pub const INTERNAL: &str = "pawabase.internal";
const COMPONENT: &str = "runner";
const MAX_INTERNAL: usize = 32 * 1024 * 1024;
/// How much of each place is wiped by writing over it. More than this is given back to the system, which makes every processor wait: with calls side by
/// side that took ten times as long as the calls. Linux from 6.7 says which pages a call changed, so only those are written and stay in memory.
const KEPT: usize = 16 << 20;

/// What a running function may ask of the project.
#[async_trait::async_trait]
pub trait Host: Send + Sync + 'static {
    async fn ask(&self, request: http::Request<Bytes>) -> http::Response<Bytes>;
}

#[derive(RuntimeFactors)]
struct Factors {
    otel: OtelFactor,
    wasi: WasiFactor,
    variables: VariablesFactor,
    outbound_networking: OutboundNetworkingFactor,
    outbound_http: OutboundHttpFactor,
}

#[derive(Clone, Debug)]
pub struct Limits {
    pub memory: usize,
    pub time: Duration,
    /// How many run at once; the others wait for a place.
    pub at_once: usize,
    /// Whether functions may reach this machine and the private network. Only for development.
    pub private_network: bool,
    pub max_answer: usize,
}

impl Default for Limits {
    fn default() -> Self {
        Self { memory: 64 << 20, time: Duration::from_secs(30), at_once: 16, private_network: false, max_answer: 8 << 20 }
    }
}

#[derive(Debug)]
pub enum Failure {
    /// It ran longer than it may.
    Time,
    /// No place came free in time.
    Busy,
    /// The sandbox was ended before it answered: out of memory, or a crash.
    Crashed(String),
    TooLarge,
}

pub struct Sandbox {
    app: FactorsExecutorApp<Factors, ()>,
    handler: ProxyIndices,
    places: Arc<Semaphore>,
    limits: Limits,
}

impl Sandbox {
    /// Loads the runner. Compiling it takes a while, so the result is kept in the folder `compiled` and only made again when the runner or this program changed.
    pub async fn load(runner: &Path, compiled: &Path, limits: Limits) -> Result<Self> {
        let mut config = spin_core::Config::default();
        config.wasmtime_config().memory_init_cow(true).allocation_strategy(InstanceAllocationStrategy::Pooling(pool(&limits)));
        let builder: EngineBuilder<_> = spin_core::Engine::builder(&config)?;
        let factors = Factors {
            otel: OtelFactor::new("4.4.0", false)?,
            wasi: WasiFactor::new(DummyFilesMounter),
            variables: VariablesFactor::default(),
            outbound_networking: OutboundNetworkingFactor::new(),
            outbound_http: OutboundHttpFactor::default(),
        };
        let executor = Arc::new(FactorsExecutor::new(builder, factors)?);
        let locked = serde_json::json!({
            "spin_lock_version": 1, "metadata": {"name": "functions"}, "triggers": [],
            "components": [{"id": COMPONENT, "source": {"content_type": "application/wasm", "source": "file:///runner"},
                            "metadata": {"allowed_outbound_hosts": ["http://*:*", "https://*:*"]}}],
        });
        let app = App::new("functions", serde_json::from_value(locked)?);
        // addresses that stand for an IPv4 one (NAT64, 6to4) count as public, whatever is behind them
        let blocked = if limits.private_network { vec![] } else { vec!["64:ff9b::/96".parse()?, "2002::/16".parse()?] };
        let networking = Networking { block_private_networks: !limits.private_network, blocked_ip_networks: blocked, ..Default::default() };
        let config = FactorsRuntimeConfig { outbound_networking: Some(networking), ..Default::default() };
        let loader = Loader { runner: runner.to_owned(), compiled: compiled.to_owned() };
        let app = executor.load_app(app, config, &loader, None, ()).await?;
        let handler = ProxyIndices::new(app.get_instance_pre(COMPONENT)?)?;
        Ok(Self { app, handler, places: Arc::new(Semaphore::new(limits.at_once)), limits })
    }

    pub fn free_places(&self) -> usize { self.places.available_permits() }

    /// Runs one call and waits for its whole answer.
    pub async fn call(&self, body: Bytes, time: Option<Duration>, host: Arc<dyn Host>) -> Result<http::Response<Bytes>, Failure> {
        let limit = time.unwrap_or(self.limits.time).min(self.limits.time);
        let place = tokio::time::timeout(limit, self.places.clone().acquire_owned()).await.map_err(|_| Failure::Busy)?.map_err(|_| Failure::Busy)?;
        match tokio::time::timeout(limit, self.run(body, host, place)).await { Err(_) => Err(Failure::Time), Ok(result) => result }
    }

    async fn run(&self, body: Bytes, host: Arc<dyn Host>, place: OwnedSemaphorePermit) -> Result<http::Response<Bytes>, Failure> {
        let crashed = |error: anyhow::Error| Failure::Crashed(format!("{error:#}"));
        let mut builder = self.app.prepare(COMPONENT).map_err(crashed)?;
        builder.store_builder().max_memory_size(self.limits.memory);
        builder.factor_builder::<OutboundHttpFactor>().ok_or_else(|| crashed(anyhow!("no http factor")))?
            .set_request_interceptor(Inside(host)).map_err(crashed)?;
        let (instance, mut store) = builder.instantiate(()).await.map_err(crashed)?;
        // code that never pauses is made to, every tick: others go on beside it, and it can be ended
        store.as_mut().set_epoch_deadline(1);
        store.as_mut().epoch_deadline_async_yield_and_update(1);
        let handler = self.handler.load(&mut store, &instance).map_err(|e| crashed(e.into()))?;
        let request = http::Request::post("http://functions.internal/")
            .body(Full::new(body).map_err(|never| match never {}).boxed_unsync()).map_err(|e| crashed(e.into()))?;
        let (tell, told) = oneshot::channel();
        let mut wasi = OutboundHttpFactor::get_wasi_http_impl(store.data_mut().factors_instance_state_mut()).ok_or_else(|| crashed(anyhow!("no http")))?;
        let request = wasi.new_incoming_request(Scheme::Http, request).map_err(|e| crashed(e.into()))?;
        let out = wasi.new_response_outparam(tell).map_err(|e| crashed(e.into()))?;
        let running = Running(tokio::spawn(async move {
            let _place = place; // free again when the sandbox is gone, not when its caller stopped waiting
            handler.wasi_http_incoming_handler().call_handle(&mut store, request, out).await.map_err(anyhow::Error::from)
        }));
        match told.await {
            Ok(Ok(answer)) => {
                let (parts, body) = answer.into_parts();
                let body = Limited::new(body, self.limits.max_answer).collect().await.map_err(|error| {
                    if error.is::<http_body_util::LengthLimitError>() { Failure::TooLarge } else { Failure::Crashed(error.to_string()) }
                })?;
                Ok(http::Response::from_parts(parts, body.to_bytes()))
            }
            Ok(Err(code)) => Err(Failure::Crashed(format!("{code:?}"))),
            Err(_) => Err(running.why().await),
        }
    }
}

/// The task a sandbox runs in: dropping it ends the sandbox, so a call that ran out of time does not go on.
struct Running(tokio::task::JoinHandle<Result<()>>);
impl Running {
    async fn why(mut self) -> Failure {
        match (&mut self.0).await {
            Ok(Ok(())) => Failure::Crashed("the function ended without an answer".into()),
            Ok(Err(error)) => Failure::Crashed(format!("{error:#}")),
            Err(error) => Failure::Crashed(error.to_string()),
        }
    }
}
impl Drop for Running {
    fn drop(&mut self) { self.0.abort() }
}

/// Answers what a function asks of the project, and lets everything else out to the network.
struct Inside(Arc<dyn Host>);
#[async_trait::async_trait]
impl OutboundHttpInterceptor for Inside {
    async fn intercept(&self, request: InterceptRequest) -> HttpResult<InterceptOutcome> {
        if !request.uri().host().is_some_and(|host| host.trim_end_matches('.').eq_ignore_ascii_case(INTERNAL)) {
            return Ok(InterceptOutcome::Continue(request));
        }
        let (parts, body) = request.into_hyper_request().into_parts();
        let body = Limited::new(body, MAX_INTERNAL).collect().await.map_err(|_| ErrorCode::HttpRequestBodySize(None))?.to_bytes();
        let answer = self.0.ask(http::Request::from_parts(parts, body)).await;
        Ok(InterceptOutcome::Complete(answer.map(|body| Full::new(body).map_err(|never| match never {}).boxed_unsync())))
    }
}

/// Room for the calls that run at once, made beforehand. Two more, for ones that are just ending.
fn pool(limits: &Limits) -> PoolingAllocationConfig {
    let calls = limits.at_once as u32 + 2;
    let mut pool = PoolingAllocationConfig::default();
    pool.total_component_instances(calls).total_core_instances(calls * 20).total_memories(calls * 2).total_tables(calls * 8).total_stacks(calls * 2)
        .max_component_instance_size(10 << 20).max_core_instance_size(10 << 20).table_elements(100_000).max_tables_per_module(4)
        .max_memory_size(limits.memory.next_multiple_of(64 << 10)).max_unused_warm_slots(calls)
        .linear_memory_keep_resident(KEPT).table_keep_resident(1 << 20).async_stack_keep_resident(64 << 10).pagemap_scan(Enabled::Auto);
    pool
}

/// A call as the runner reads it: two lengths, the head, the code, the body. The code goes as it is: as JSON, a large one would take twice as long to read.
pub fn pack(head: &serde_json::Value, code: &str, body: &[u8]) -> Bytes {
    let head = head.to_string();
    let mut out = Vec::with_capacity(8 + head.len() + code.len() + body.len());
    out.extend((head.len() as u32).to_be_bytes());
    out.extend((code.len() as u32).to_be_bytes());
    for part in [head.as_bytes(), code.as_bytes(), body] { out.extend(part); }
    out.into()
}

struct Loader { runner: PathBuf, compiled: PathBuf }
impl Loader {
    /// Named after the runner it was made from: a newer program often brings a file with an older date.
    fn kept(&self) -> Result<PathBuf> {
        let about = std::fs::metadata(&self.runner).with_context(|| format!("no function runner at {}", self.runner.display()))?;
        let changed = about.modified()?.duration_since(std::time::UNIX_EPOCH).map_or(0, |t| t.as_millis());
        Ok(self.compiled.join(format!("runner-{}-{changed}.cwasm", about.len())))
    }
}
#[async_trait::async_trait]
impl ComponentLoader<Factors, ()> for Loader {
    async fn load_component(&self, engine: &wasmtime::Engine, _: &spin_app::AppComponent, _: &impl TriggerDependenciesComposer) -> Result<Component> {
        let kept = self.kept()?;
        // SAFETY: only this program writes the file, in a folder of its own. Wasmtime refuses one made by another version or for another processor.
        let open = || unsafe { Component::deserialize_file(engine, &kept) };
        if kept.exists() {
            match open() { Ok(component) => return Ok(component), Err(error) => tracing::info!(%error, "making the function runner ready again") }
        }
        let wasm = std::fs::read(&self.runner)?;
        let made = { let engine = engine.clone(); tokio::task::spawn_blocking(move || engine.precompile_component(&wasm)).await?? };
        std::fs::create_dir_all(&self.compiled)?;
        for old in std::fs::read_dir(&self.compiled)?.flatten() { if old.file_name().to_string_lossy().starts_with("runner-") { let _ = std::fs::remove_file(old.path()); } }
        let part = self.compiled.join(format!("part-{}", std::process::id()));
        std::fs::write(&part, made)?;
        std::fs::rename(&part, &kept)?;
        // from the file, so its pages are shared and can be let go of
        Ok(open()?)
    }
}
