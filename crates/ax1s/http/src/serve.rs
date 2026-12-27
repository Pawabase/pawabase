//! Takes connections, and lets them finish when the app stops.

use crate::{
    Body, Listener, Response, Result, Stopping, connection::Connection, options::Settings,
    router::Router,
};
use hyper::{body::Incoming, service::service_fn};
use hyper_util::{
    rt::{TokioExecutor, TokioIo, TokioTimer},
    server::{conn::auto, graceful::GracefulShutdown},
};
use std::{convert::Infallible, io, pin::pin, sync::Arc, time::Duration};
use tokio::sync::{Semaphore, watch};

/// With the feature `tls`, how connections become secure, if they do.
#[cfg(feature = "tls")]
pub(crate) type Secure = Option<crate::Tls>;
#[cfg(not(feature = "tls"))]
pub(crate) type Secure = ();

macro_rules! talk {
    ($builder:ident, $stream:ident, $service:ident, $watcher:ident) => {{
        let connection = $builder.serve_connection_with_upgrades(TokioIo::new($stream), $service);
        if let Err(error) = $watcher.watch(connection.into_owned()).await {
            tracing::debug!("a connection ended early: {error}");
        }
    }};
}

pub(crate) async fn run(
    router: Router,
    listener: impl Listener,
    settings: Settings,
    secure: Secure,
    stop: impl Future<Output = ()> + Send,
) -> Result {
    let router = Arc::new(router);
    let open = GracefulShutdown::new();
    let room = Arc::new(Semaphore::new(settings.connections));
    let mut builder = auto::Builder::new(TokioExecutor::new());
    builder
        .http1()
        .timer(TokioTimer::new())
        .header_read_timeout(settings.header_wait)
        .pipeline_flush(true)
        .http2()
        .timer(TokioTimer::new())
        .keep_alive_interval(Duration::from_secs(30));
    let builder = Arc::new(builder);
    tracing::info!("listening on {}", listener.place());

    let (stop_all, stopping) = watch::channel(());
    let stopping = Stopping(Some(stopping));
    #[cfg(not(feature = "tls"))]
    let () = secure;
    let mut stop = pin!(stop);
    loop {
        let next = async {
            let permit = room.clone().acquire_owned().await;
            (listener.accept().await, permit)
        };
        let (accepted, permit) = tokio::select! {
            biased;
            () = &mut stop => break,
            next = next => next,
        };
        let (stream, peer) = match accepted {
            Ok(accepted) => accepted,
            Err(error) => {
                accept_failed(error).await;
                continue;
            }
        };
        let (builder, router, watcher) = (builder.clone(), router.clone(), open.watcher());
        let connection =
            Arc::new(Connection { peer, stopping: stopping.clone(), _place: permit.ok() });
        #[cfg(feature = "tls")]
        let secure = secure.clone();
        tokio::spawn(async move {
            let service = service_fn(move |req| {
                let (router, connection) = (router.clone(), connection.clone());
                async move {
                    Ok::<_, Infallible>(answer(&router, req, connection, settings.max_body).await)
                }
            });
            #[cfg(feature = "tls")]
            if let Some(tls) = secure {
                match tls.accept(stream).await {
                    Ok(stream) => talk!(builder, stream, service, watcher),
                    Err(error) => tracing::debug!("a connection did not become secure: {error}"),
                }
                return;
            }
            talk!(builder, stream, service, watcher);
        });
    }

    drop((listener, stopping));
    let _ = stop_all.send(());
    let all = async {
        open.shutdown().await;
        // What took over its connection, such as a WebSocket, holds a `Stopping`.
        stop_all.closed().await;
    };
    tokio::select! {
        () = all => {}
        () = tokio::time::sleep(settings.drain) => {
            tracing::warn!("stopped while requests were still open");
        }
    }
    Ok(())
}

async fn answer(
    router: &Router,
    req: http::Request<Incoming>,
    connection: Arc<Connection>,
    most: usize,
) -> Response {
    router.answer(req.map(|body| Body::incoming(body, most)), connection).await
}

/// One connection failing is nothing. Having no more file handles is, and gets better with time.
async fn accept_failed(error: io::Error) {
    use io::ErrorKind::{ConnectionAborted, ConnectionRefused, ConnectionReset, Interrupted};
    if matches!(error.kind(), ConnectionAborted | ConnectionRefused | ConnectionReset | Interrupted)
    {
        return;
    }
    tracing::error!("cannot take connections: {error}");
    tokio::time::sleep(Duration::from_millis(200)).await;
}

/// Ctrl-C or SIGTERM.
pub(crate) async fn asked_to_stop() {
    let ctrl_c = async {
        if tokio::signal::ctrl_c().await.is_err() {
            std::future::pending::<()>().await;
        }
    };
    #[cfg(unix)]
    let terminate = async {
        match tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
            Ok(mut signal) => drop(signal.recv().await),
            Err(_) => std::future::pending().await,
        }
    };
    #[cfg(not(unix))]
    let terminate = std::future::pending::<()>();
    tokio::select! {
        () = ctrl_c => {}
        () = terminate => {}
    }
}
