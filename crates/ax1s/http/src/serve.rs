//! Takes connections, and lets them finish when the app stops.

use crate::{
    Body, IntoResponse, Response, Result, Stopping, body::too_large, connection::Connection,
    options::Settings, router::Router,
};
use http::header::CONTENT_LENGTH;
use hyper::{body::Incoming, service::service_fn};
use hyper_util::{
    rt::{TokioExecutor, TokioIo, TokioTimer},
    server::{conn::auto, graceful::GracefulShutdown},
};
use std::{convert::Infallible, io, pin::pin, sync::Arc, time::Duration};
use tokio::{
    net::TcpListener,
    sync::{Semaphore, watch},
};

pub(crate) async fn run(
    router: Router,
    listener: TcpListener,
    settings: Settings,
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
    if let Ok(address) = listener.local_addr() {
        tracing::info!("listening on http://{address}");
    }

    let (stop_all, stopping) = watch::channel(());
    let stopping = Stopping(Some(stopping));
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
        let _ = stream.set_nodelay(true);
        let (builder, router, watcher) = (builder.clone(), router.clone(), open.watcher());
        let connection = Arc::new(Connection {
            peer: Some(peer),
            stopping: stopping.clone(),
            _place: permit.ok(),
        });
        tokio::spawn(async move {
            let service = service_fn(move |req| {
                let (router, connection) = (router.clone(), connection.clone());
                async move {
                    Ok::<_, Infallible>(answer(&router, req, connection, settings.max_body).await)
                }
            });
            let connection = builder.serve_connection_with_upgrades(TokioIo::new(stream), service);
            if let Err(error) = watcher.watch(connection.into_owned()).await {
                tracing::debug!("a connection ended early: {error}");
            }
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
    let length = req.headers().get(CONTENT_LENGTH).and_then(|value| value.to_str().ok());
    if length.and_then(|value| value.parse::<u64>().ok()).is_some_and(|size| size > most as u64) {
        return too_large().into_response();
    }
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
