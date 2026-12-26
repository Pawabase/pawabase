//! The functions process by itself, for this crate's tests. The program starts it as `pawabase functions`.
#[tokio::main]
async fn main() -> anyhow::Result<()> {
    pawabase_functions::process::main(pawabase_functions::process::Settings::read()?).await
}
