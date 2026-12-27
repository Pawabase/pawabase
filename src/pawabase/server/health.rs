//! `pawabase health`: asks a running server whether it is up.

use std::time::Duration;

use crate::engine::settings::Settings;
use anyhow::{Result, ensure};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::TcpStream,
};

const PATIENCE: Duration = Duration::from_secs(3);

/// For a container's health check. The program asks itself, so the image needs no other program
/// such as `curl`. The request is written by hand: it is one line and needs no HTTP client.
pub async fn health(settings: &Settings) -> Result<()> {
    let ask = async {
        let mut connection = TcpStream::connect(("127.0.0.1", settings.listen.port())).await?;
        connection
            .write_all(b"GET /healthz HTTP/1.1\r\nhost: localhost\r\nconnection: close\r\n\r\n")
            .await?;
        let mut answer = String::new();
        connection.read_to_string(&mut answer).await?;
        ensure!(answer.starts_with("HTTP/1.1 200"), "not ready");
        Ok(())
    };
    tokio::time::timeout(PATIENCE, ask).await?
}
