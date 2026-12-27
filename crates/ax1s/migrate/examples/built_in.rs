//! Runs the files in `examples/migrations`, shows what ran, and undoes the last one.
//!
//! ```sh
//! cargo run -p ax1s-migrate --example built_in --features sqlite
//! ```

use ax1s_core::Result;
use ax1s_db::Db;
use ax1s_migrate::migrations;

#[tokio::main]
async fn main() -> Result {
    let db = Db::connect("sqlite::memory:").await?;
    let migrations = migrations!("examples/migrations");

    for change in migrations.up(&db).await? {
        println!("ran     {} in {:?}", change.name, change.took);
    }
    for change in migrations.down(&db, 1).await? {
        println!("undid   {}", change.name);
    }
    for status in migrations.status(&db).await? {
        println!("status  {status}");
    }
    Ok(())
}
