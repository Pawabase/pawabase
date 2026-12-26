//! What must hold for mail as a whole: escaping, limits, holding back, and whose password goes
//! where.

use crate::templates::fill;
use axum::http::StatusCode;
use kernel::testing::{self, Client, SECRET};
use serde_json::{Value, json};

#[test]
fn only_html_is_escaped() {
    let (subject, html, text) = fill(
        "{{ a }}",
        Some("<p>{{ a }}</p>"),
        Some("{{ a }}"),
        &json!({"a": "<b> & c"}),
    )
    .unwrap();
    assert_eq!(
        (subject.as_str(), text.as_deref()),
        ("<b> & c", Some("<b> & c"))
    );
    assert_eq!(html.as_deref(), Some("<p>&lt;b&gt; &amp; c</p>"));
}
#[test]
fn a_template_that_never_ends_is_stopped() {
    assert!(
        fill(
            "",
            Some(
                "{% for i in range(9999) %}{% for j in range(9999) %}x{% endfor %}{% endfor \
                    %}"
            ),
            None,
            &json!({})
        )
        .is_err()
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_message_from_asking_to_the_log() {
    let app = testing::app("mail", &[crate::MIGRATIONS]).await;
    app.db()
        .await
        .unwrap()
        .batch_execute(
            "CREATE SCHEMA IF NOT EXISTS fn; CREATE TABLE IF NOT EXISTS fn.env (name text \
                PRIMARY KEY, sealed bytea NOT NULL)",
        )
        .await
        .unwrap();
    let router = crate::install(&app).await.unwrap();
    let admin = Client::new(&app, router, SECRET);
    let ask = async |method: &str, path: &str, body: Value| {
        let a = admin.ask(method, path, body).await;
        (
            a.status,
            if a.status == 204 {
                Value::Null
            } else {
                a.json()
            },
        )
    };

    // without a provider it is written down and held back
    let (status, held) = ask(
        "POST",
        "/mail/v1/manage/mail/send",
        json!({"to": "a@example.com", "subject": "s", "text": "t"}),
    )
    .await;
    assert_eq!((status.as_u16(), &held["suppressed"]), (200, &json!(true)));
    // what is waiting can be cancelled, once
    let (status, waits) = ask(
        "POST",
        "/mail/v1/send",
        json!({
            "to": ["a@example.com"],
            "text": "t",
            "scheduled_at": "2999-01-01T00:00:00Z",
        }),
    )
    .await;
    assert_eq!(
        (status.as_u16(), &waits["status"]),
        (201, &json!("scheduled"))
    );
    let cancel = format!(
        "/mail/v1/manage/mail/log/{}/cancel",
        waits["id"].as_str().unwrap()
    );
    assert_eq!(ask("POST", &cancel, json!({})).await.0, StatusCode::OK);
    assert_eq!(
        ask("POST", &cancel, json!({})).await.0,
        StatusCode::CONFLICT
    );

    // a password stays with the server it was given for, and is never shown
    let provider = "/mail/v1/manage/mail/provider";
    let (_, saved) = ask(
        "PUT",
        provider,
        json!({
            "host": "127.0.0.1",
            "port": 1,
            "use_tls": false,
            "username": "u",
            "password": "p4ss",
            "from": "a@example.com",
        }),
    )
    .await;
    assert!(!saved.to_string().contains("p4ss"), "{saved}");
    assert_eq!(
        ask(
            "PUT",
            provider,
            json!({
                "host": "other.example.com",
                "password": saved["provider"]["password"],
            })
        )
        .await
        .0
        .as_u16()
            / 100,
        4
    );
    assert_eq!(
        ask(
            "PUT",
            provider,
            json!({"host": "127.0.0.1", "password": "secret://NOT_THERE"})
        )
        .await
        .0
        .as_u16()
            / 100,
        4
    );
    assert_eq!(
        ask(
            "POST",
            "/mail/v1/manage/mail/send",
            json!({"to": "a@example.com", "text": "t"})
        )
        .await
        .0,
        StatusCode::BAD_GATEWAY
    );

    // events need the right signature
    ask(
        "PUT",
        provider,
        json!({"kind": "sendly", "api_key": "sk_test_x", "webhook_secret": "w"}),
    )
    .await;
    assert_eq!(
        ask(
            "POST",
            "/mail/v1/hooks/sendly",
            json!({"type": "message.delivered"})
        )
        .await
        .0,
        StatusCode::UNAUTHORIZED
    );
}
