//! Reads a form as JSON, checks it, and prints everything that is wrong.
//!
//! `cargo run -p ax1s-validate --example signup`

use ax1s_validate::Validate;
use serde::Deserialize;

#[derive(Deserialize, Validate)]
#[serde(rename_all = "camelCase")]
struct NewUser {
    #[check(len(2..=50))]
    name: String,
    #[check(email)]
    email: String,
    #[check(len(12..), message = "Use at least 12 characters.")]
    password: String,
    #[check(matches(password))]
    repeat_password: String,
    #[check(url)]
    website: Option<String>,
    #[check(len(1..=5), each(nested))]
    phones: Vec<Phone>,
    #[check(with(not_taken))]
    username: String,
}

#[derive(Deserialize, Validate)]
struct Phone {
    #[check(starts_with("+"), len(8..=16))]
    number: String,
    #[check(one_of("home", "work"))]
    kind: String,
}

fn not_taken(name: &str) -> Result<(), String> {
    match name {
        "admin" | "root" => Err(format!("{name} is taken.")),
        _ => Ok(()),
    }
}

fn main() -> ax1s_core::Result {
    let user: NewUser = serde_json::from_str(
        r#"{ "name": "A", "email": "ada@", "password": "secret", "repeatPassword": "Secret",
             "website": "example.com", "phones": [{ "number": "0171", "kind": "car" }],
             "username": "admin" }"#,
    )?;
    match user.validate() {
        Ok(()) => println!("{} may come in.", user.name),
        Err(error) => println!("{:#}", error.body()),
    }
    Ok(())
}
