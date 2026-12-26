//! Running a call: making its sandbox, handing it the request, and waiting for the answer.

use std::{path::Path, sync::Arc, time::Duration};

use anyhow::{Result, anyhow};
use bytes::Bytes;
use http_body_util::{BodyExt, Full, LengthLimitError, Limited};
use spin_app::App;
use spin_core::EngineBuilder;
use spin_factor_outbound_http::OutboundHttpFactor;
use spin_factors_executor::{FactorsExecutor, FactorsExecutorApp};
use tokio::sync::{OwnedSemaphorePermit, Semaphore, oneshot};
use wasmtime::InstanceAllocationStrategy;
use wasmtime_wasi_http::p2::bindings::{ProxyIndices, http::types::Scheme};

use crate::{
    Failure, Host, Limits,
    factors::{Factors, FactorsRuntimeConfig, networking},
    host::Interceptor,
    loader::Loader,
    pool::pool,
};

/// What the runner is called inside Spin.
const COMPONENT: &str = "runner";

/// The runner, ready to be started for a call.
pub struct Sandbox {
    app: FactorsExecutorApp<Factors, ()>,
    handler: ProxyIndices,
    /// One permit for each call that may run now.
    places: Arc<Semaphore>,
    limits: Limits,
}

fn crashed(error: impl Into<anyhow::Error>) -> Failure {
    Failure::Crashed(format!("{:#}", error.into()))
}

impl Sandbox {
    /// Loads the runner.
    ///
    /// Compiling it takes a while, so the result is kept in the folder `compiled` and only made
    /// again when the runner or this program changed.
    ///
    /// # Errors
    ///
    /// When there is no runner at that path, or `compiled` cannot be written to.
    pub async fn load(runner: &Path, compiled: &Path, limits: Limits) -> Result<Self> {
        let mut config = spin_core::Config::default();
        config
            .wasmtime_config()
            // A sandbox starts from the runner's memory and copies only the pages it changes.
            .memory_init_cow(true)
            .allocation_strategy(InstanceAllocationStrategy::Pooling(pool(&limits)));
        let builder: EngineBuilder<_> = spin_core::Engine::builder(&config)?;
        let executor = Arc::new(FactorsExecutor::new(builder, Factors::new()?)?);

        // Spin reads an application from a lock file. Ours has one component, and is never on disk.
        // Every host is allowed here; `networking` is what keeps functions off private networks.
        let locked = serde_json::json!({
            "spin_lock_version": 1,
            "metadata": {"name": "functions"},
            "triggers": [],
            "components": [{
                "id": COMPONENT,
                "source": {"content_type": "application/wasm", "source": "file:///runner"},
                "metadata": {"allowed_outbound_hosts": ["http://*:*", "https://*:*"]},
            }],
        });
        let app = App::new("functions", serde_json::from_value(locked)?);
        let config = FactorsRuntimeConfig {
            outbound_networking: Some(networking(&limits)?),
            ..Default::default()
        };
        let loader = Loader {
            runner: runner.to_owned(),
            compiled: compiled.to_owned(),
        };
        let app = executor.load_app(app, config, &loader, None, ()).await?;
        let handler = ProxyIndices::new(app.get_instance_pre(COMPONENT)?)?;
        Ok(Self {
            app,
            handler,
            places: Arc::new(Semaphore::new(limits.at_once)),
            limits,
        })
    }

    /// How many more calls could start now without waiting.
    pub fn free_places(&self) -> usize {
        self.places.available_permits()
    }

    /// Runs one call and waits for its whole answer.
    ///
    /// `body` is what [`pack`](crate::pack) made. `time` can only shorten [`Limits::time`]. A call
    /// that runs out of time is ended, not left to run on.
    pub async fn call(
        &self,
        body: Bytes,
        time: Option<Duration>,
        host: Arc<dyn Host>,
    ) -> Result<http::Response<Bytes>, Failure> {
        let limit = time.unwrap_or(self.limits.time).min(self.limits.time);
        let place = tokio::time::timeout(limit, self.places.clone().acquire_owned())
            .await
            .map_err(|_| Failure::Busy)?
            .map_err(|_| Failure::Busy)?;
        match tokio::time::timeout(limit, self.run(body, host, place)).await {
            Err(_) => Err(Failure::Time),
            Ok(result) => result,
        }
    }

    async fn run(
        &self,
        body: Bytes,
        host: Arc<dyn Host>,
        place: OwnedSemaphorePermit,
    ) -> Result<http::Response<Bytes>, Failure> {
        let mut builder = self.app.prepare(COMPONENT).map_err(crashed)?;
        builder.store_builder().max_memory_size(self.limits.memory);
        builder
            .factor_builder::<OutboundHttpFactor>()
            .ok_or_else(|| crashed(anyhow!("no http factor")))?
            .set_request_interceptor(Interceptor(host))
            .map_err(crashed)?;
        let (instance, mut store) = builder.instantiate(()).await.map_err(crashed)?;
        // Code that never pauses is made to, every tick: others go on beside it, and it can be
        // ended. Without this, `while (true) {}` would hold a processor for good.
        store.as_mut().set_epoch_deadline(1);
        store.as_mut().epoch_deadline_async_yield_and_update(1);
        let handler = self.handler.load(&mut store, &instance).map_err(crashed)?;

        let request = http::Request::post("http://functions.internal/")
            .body(
                Full::new(body)
                    .map_err(|never| match never {})
                    .boxed_unsync(),
            )
            .map_err(crashed)?;
        let (tell, told) = oneshot::channel();
        let mut wasi =
            OutboundHttpFactor::get_wasi_http_impl(store.data_mut().factors_instance_state_mut())
                .ok_or_else(|| crashed(anyhow!("no http")))?;
        let request = wasi
            .new_incoming_request(Scheme::Http, request)
            .map_err(crashed)?;
        let out = wasi.new_response_outparam(tell).map_err(crashed)?;

        // The call runs beside us: its answer may begin before the function has ended.
        let running = Running(tokio::spawn(async move {
            // Free again when the sandbox is gone, not when its caller stopped waiting.
            let _place = place;
            handler
                .wasi_http_incoming_handler()
                .call_handle(&mut store, request, out)
                .await
                .map_err(anyhow::Error::from)
        }));
        match told.await {
            Ok(Ok(answer)) => {
                let (parts, body) = answer.into_parts();
                let body = Limited::new(body, self.limits.max_answer)
                    .collect()
                    .await
                    .map_err(|error| {
                        if error.is::<LengthLimitError>() {
                            Failure::TooLarge
                        } else {
                            Failure::Crashed(error.to_string())
                        }
                    })?;
                Ok(http::Response::from_parts(parts, body.to_bytes()))
            }
            Ok(Err(code)) => Err(Failure::Crashed(format!("{code:?}"))),
            // It ended without saying anything; the task knows more.
            Err(_) => Err(running.why().await),
        }
    }
}

/// The task a sandbox runs in.
///
/// Dropping it ends the sandbox, so a call that ran out of time does not go on.
struct Running(tokio::task::JoinHandle<Result<()>>);

impl Running {
    /// Why the task ended before there was an answer.
    async fn why(mut self) -> Failure {
        match (&mut self.0).await {
            Ok(Ok(())) => Failure::Crashed("the function ended without an answer".into()),
            Ok(Err(error)) => Failure::Crashed(format!("{error:#}")),
            Err(error) => Failure::Crashed(error.to_string()),
        }
    }
}

impl Drop for Running {
    fn drop(&mut self) {
        self.0.abort();
    }
}
