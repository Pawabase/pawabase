//! Encryption is there when it is asked for.
#![cfg(feature = "tls")]

use ax1s_queue::Queue;

/// A server that does not speak TLS is an error. A missing encryption library would be a panic.
#[tokio::test]
async fn an_encrypted_address_is_understood() {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    tokio::spawn(async move {
        while let Ok((stream, _)) = listener.accept().await {
            drop(stream)
        }
    });
    let queue = async { Queue::redis(format!("rediss://{address}")).await.map(drop) };
    let error = match tokio::time::timeout(std::time::Duration::from_secs(5), queue).await {
        Ok(result) => format!("{:?}", result.unwrap_err()),
        Err(_) => "too slow".into(),
    };
    assert!(!error.contains("feature"), "{error}");
}
