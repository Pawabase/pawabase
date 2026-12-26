//! `/rest/v1/manage/policies/try`: trying a policy on someone made up, before it is saved.

use std::sync::Arc;

use axum::{Json, extract::State};
use kernel::{
    Admin, App, Caller, Credential, Org, Result,
    caller::policy_context,
    policy::{Cond, Param, Params, Where},
};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::schema::names::find_table;

/// A policy to try, on whom, and with which row.
#[derive(Deserialize)]
pub struct TryRequest {
    policy: Value,
    table: Option<String>,
    record: Option<Value>,
    #[serde(default)]
    input: Option<Value>,
    #[serde(default)]
    caller: PretendedCaller,
}

/// Someone made up. Not `authenticated` is nobody.
#[derive(Default, Deserialize)]
#[serde(default)]
struct PretendedCaller {
    authenticated: bool,
    user_id: Option<String>,
    email: Option<String>,
    roles: Vec<String>,
    permissions: Vec<String>,
    org_id: Option<String>,
    org_role: Option<String>,
}

/// `POST /policies/try`: what a policy says about someone made up, and the SQL it becomes.
/// Changes nothing.
pub async fn attempt(
    State(app): State<Arc<App>>,
    _: Admin,
    Json(body): Json<TryRequest>,
) -> Result<Json<Value>> {
    let catalog = app.catalog();
    let cond = Cond::read(&body.policy)?;
    let caller = body.caller.authenticated.then(|| Caller {
        id: body.caller.user_id.unwrap_or_else(|| "example".into()),
        email: body.caller.email,
        roles: body.caller.roles,
        permissions: body.caller.permissions,
        kind: "user".into(),
        aal: "aal1".into(),
        org: body.caller.org_id.map(|id| Org {
            slug: id.clone(),
            id,
            role: body.caller.org_role.unwrap_or_else(|| "member".into()),
            permissions: vec![],
            teams: vec![],
        }),
        ..Default::default()
    });
    let mut ctx = policy_context(
        caller.as_ref(),
        &Credential::Publishable {
            id: "example".into(),
        },
        json!({"method": "GET", "path": "/", "ip": "203.0.113.7"}),
        &app.keys().values,
    );
    if let Some(record) = &body.record {
        ctx["record"] = record.clone();
    }
    if let Some(input) = &body.input {
        ctx["input"] = input.clone();
    }
    let mut answer = json!({"allowed": cond.evaluate(&ctx, &catalog.policies)?});
    if let Some(table) = &body.table {
        let mut params = Params::default();
        if let Some(map) = ctx.as_object_mut() {
            map.remove("record");
        }
        let sql = cond.to_sql(
            &ctx,
            &catalog.policies,
            find_table(&catalog, table)?,
            "t",
            &mut params,
        )?;
        answer["sql"] = json!(match sql {
            Where::All => "true".to_owned(),
            Where::None => "false".to_owned(),
            Where::If(sql) => sql,
        });
        answer["params"] = json!(
            params
                .0
                .iter()
                .map(|p| match p {
                    Param::Text(t) => json!(t),
                    Param::List(l) => json!(l),
                })
                .collect::<Vec<_>>()
        );
    }
    Ok(Json(answer))
}
