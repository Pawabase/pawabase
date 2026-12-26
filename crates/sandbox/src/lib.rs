//! Spin, inside our own program: every call of a function gets a sandbox of its own, made for that call and thrown away after it.
//!
//! One component (`runner.wasm`) runs every function. A call brings the function's code with it, so deploying needs no restart and one function never
//! sees another's code or values. What a function asks of the project (`http://pawabase.internal/...`) never touches the network: [`Host`] answers it here.

use std::{path::Path, sync::Arc, time::{Duration, Instant}};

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
use tokio::sync::{Semaphore, oneshot};
use wasmtime_wasi_http::p2::{HttpResult, bindings::{ProxyIndices, http::types::{ErrorCode, Scheme}}};

/// Where a function finds the project. Requests to it are answered by [`Host`].
pub const INTERNAL: &str = "pawabase.internal";
const COMPONENT: &str = "runner";
const MAX_INTERNAL: usize = 32 * 1024 * 1024;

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
    /// Loads the runner. Compiling it takes a while, so the result is kept at `compiled` and only made again when the runner or this program changed.
    pub async fn load(runner: &Path, compiled: &Path, limits: Limits) -> Result<Self> {
        let mut config = spin_core::Config::default();
        config.wasmtime_config().memory_init_cow(true);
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
                            "metadata": {"allowed_outbound_hosts": ["*://*:*"]}}],
        });
        let app = App::new("functions", serde_json::from_value(locked)?);
        let networking = Networking { block_private_networks: !limits.private_network, ..Default::default() };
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
        let _place = tokio::time::timeout(limit, self.places.acquire()).await.map_err(|_| Failure::Busy)?.map_err(|_| Failure::Busy)?;
        // the sandbox is also told its deadline, so code that never pauses ends too
        let until = Instant::now() + limit;
        match tokio::time::timeout(limit + Duration::from_millis(250), self.run(body, until, host)).await {
            Err(_) => Err(Failure::Time),
            Ok(Err(Failure::Crashed(_))) if Instant::now() >= until => Err(Failure::Time),
            Ok(result) => result,
        }
    }

    async fn run(&self, body: Bytes, until: Instant, host: Arc<dyn Host>) -> Result<http::Response<Bytes>, Failure> {
        let crashed = |error: anyhow::Error| Failure::Crashed(format!("{error:#}"));
        let mut builder = self.app.prepare(COMPONENT).map_err(crashed)?;
        builder.store_builder().max_memory_size(self.limits.memory);
        builder.factor_builder::<OutboundHttpFactor>().ok_or_else(|| crashed(anyhow!("no http factor")))?
            .set_request_interceptor(Inside(host)).map_err(crashed)?;
        let (instance, mut store) = builder.instantiate(()).await.map_err(crashed)?;
        store.set_deadline(until);
        let handler = self.handler.load(&mut store, &instance).map_err(|e| crashed(e.into()))?;
        let request = http::Request::post("http://functions.internal/")
            .body(Full::new(body).map_err(|never| match never {}).boxed_unsync()).map_err(|e| crashed(e.into()))?;
        let (tell, told) = oneshot::channel();
        let mut wasi = OutboundHttpFactor::get_wasi_http_impl(store.data_mut().factors_instance_state_mut()).ok_or_else(|| crashed(anyhow!("no http")))?;
        let request = wasi.new_incoming_request(Scheme::Http, request).map_err(|e| crashed(e.into()))?;
        let out = wasi.new_response_outparam(tell).map_err(|e| crashed(e.into()))?;
        let running = Running(tokio::spawn(async move {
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
        if request.uri().host() != Some(INTERNAL) {
            return Ok(InterceptOutcome::Continue(request));
        }
        let (parts, body) = request.into_hyper_request().into_parts();
        let body = Limited::new(body, MAX_INTERNAL).collect().await.map_err(|_| ErrorCode::HttpRequestBodySize(None))?.to_bytes();
        let answer = self.0.ask(http::Request::from_parts(parts, body)).await;
        Ok(InterceptOutcome::Complete(answer.map(|body| Full::new(body).map_err(|never| match never {}).boxed_unsync())))
    }
}

struct Loader { runner: std::path::PathBuf, compiled: std::path::PathBuf }
#[async_trait::async_trait]
impl ComponentLoader<Factors, ()> for Loader {
    async fn load_component(&self, engine: &wasmtime::Engine, _: &spin_app::AppComponent, _: &impl TriggerDependenciesComposer) -> Result<Component> {
        let modified = |path: &Path| std::fs::metadata(path).and_then(|found| found.modified()).ok();
        if modified(&self.compiled) >= modified(&self.runner) && self.compiled.exists() {
            // SAFETY: only this program writes the file, in a folder of its own. Wasmtime refuses one made by another version or for another processor.
            match unsafe { Component::deserialize_file(engine, &self.compiled) } {
                Ok(component) => return Ok(component),
                Err(error) => tracing::info!(%error, "making the function runner ready again"),
            }
        }
        let wasm = std::fs::read(&self.runner).with_context(|| format!("no function runner at {}", self.runner.display()))?;
        let engine = engine.clone();
        let component = tokio::task::spawn_blocking(move || Component::new(&engine, wasm)).await??;
        if let Some(folder) = self.compiled.parent() { std::fs::create_dir_all(folder)?; }
        let part = self.compiled.with_extension("part");
        std::fs::write(&part, component.serialize()?)?;
        std::fs::rename(&part, &self.compiled)?;
        Ok(component)
    }
}
