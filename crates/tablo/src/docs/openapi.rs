//! The data API as an OpenAPI document.

use kernel::{
    App,
    catalog::{Column, Operation, Rule},
    policy::Kind,
};
use serde_json::{Map, Value, json};

use crate::docs::{served, writable};

/// A type as OpenAPI has it.
fn json_schema(ty: &str) -> Value {
    match Kind::of(ty) {
        Kind::Bool => json!({"type": "boolean"}),
        Kind::Int => json!({"type": "integer"}),
        Kind::Number => json!({"type": "number"}),
        Kind::Uuid => json!({"type": "string", "format": "uuid"}),
        Kind::Time => json!({"type": "string", "format": "date-time"}),
        Kind::Date => json!({"type": "string", "format": "date"}),
        Kind::Json => json!({}),
        Kind::List(_) => json!({"type": "array", "items": json_schema(ty.trim_end_matches("[]"))}),
        _ => json!({"type": "string"}),
    }
}

/// The whole document: for each table its rows, and the requests that read and change them.
pub fn describe(app: &App) -> Value {
    let (mut paths, mut schemas) = (Map::new(), Map::new());
    for t in served(app) {
        let shown: Vec<&Column> = t
            .columns
            .iter()
            .filter(|c| !t.settings.hidden.contains(&c.name))
            .collect();
        let fields = |of: &[&Column]| -> Value {
            of.iter()
                .map(|c| {
                    let mut s = json_schema(&c.ty);
                    if c.nullable {
                        s["nullable"] = json!(true);
                    }
                    if let Some(text) = &c.comment {
                        s["description"] = json!(text);
                    }
                    (c.name.clone(), s)
                })
                .collect::<Map<_, _>>()
                .into()
        };
        let written: Vec<&Column> = t.columns.iter().filter(|c| writable(&t, c)).collect();
        let needed: Vec<&str> = written
            .iter()
            .filter(|c| !c.nullable && c.default.is_none())
            .map(|c| c.name.as_str())
            .collect();
        schemas.insert(t.name.clone(), json!({
            "type": "object",
            "properties": fields(&shown),
            "required": shown.iter().filter(|c| !c.nullable).map(|c| &c.name).collect::<Vec<_>>(),
        }));
        let mut input = json!({"type": "object", "properties": fields(&written)});
        if !needed.is_empty() {
            input["required"] = json!(needed);
        }
        schemas.insert(format!("{}_input", t.name), input);
        let row = json!({"$ref": format!("#/components/schemas/{}", t.name)});
        let body = |schema: Value| {
            json!({
                "required": true,
                "content": {"application/json": {"schema": schema}},
            })
        };
        let input = json!({"$ref": format!("#/components/schemas/{}_input", t.name)});
        let answer = |code: &str, schema: Value| {
            json!({
                code: {"description": "OK", "content": {"application/json": {"schema": schema}}},
                "default": {"$ref": "#/components/responses/Error"},
            })
        };
        let asked = |names: &[(&str, &str)]| -> Vec<Value> {
            names
                .iter()
                .map(|(n, d)| {
                    json!({
                        "name": n,
                        "in": "query",
                        "description": d,
                        "schema": {"type": "string"},
                    })
                })
                .collect()
        };
        let shape = [
            ("select", "The fields to give back, with commas between"),
            ("expand", "What to bring along, by a link's name"),
        ];
        let on = |o: Operation| matches!(t.settings.operations.get(&o), Some(Rule::Policy(_)));
        let about = |o: Operation, words: &str| {
            if on(o) {
                words.to_owned()
            } else {
                format!("{words} (secret key only)")
            }
        };
        let mut many = asked(&[
            ("page", "Which page, from 1"),
            ("per_page", "Rows on a page, up to 200"),
            ("sort", "Fields to sort by; - before one turns it round"),
            ("q", "Words to search for"),
            ("count", "true: count every row"),
            ("cursor", "Where the last page ended"),
        ]);
        many.extend(asked(&shape));
        many.extend(shown.iter().map(|c| {
            json!({
                "name": format!("filter[{}]", c.name),
                "in": "query",
                "description": "op.value, such as eq.5, gt.5, in.1,2 or is.null",
                "schema": {"type": "string"},
            })
        }));
        paths.insert(format!("/rest/v1/{}", t.name), json!({
            "get": {
                "tags": [t.name],
                "summary": about(Operation::List, "List"),
                "operationId": format!("list_{}", t.name),
                "parameters": many,
                "responses": answer("200", json!({
                    "type": "object",
                    "properties": {
                        "data": {"type": "array", "items": row},
                        "page": {"type": "integer"},
                        "per_page": {"type": "integer"},
                        "total": {"type": "integer", "nullable": true},
                    },
                })),
            },
            "post": {
                "tags": [t.name],
                "summary": about(Operation::Create, "Create"),
                "operationId": format!("create_{}", t.name),
                "parameters": asked(&[("on_conflict", "Change the row that has the same value in these fields instead")]),
                "requestBody": body(json!({"oneOf": [input, {"type": "array", "items": input}]})),
                "responses": answer("201", row.clone()),
            },
        }));
        if t.primary_key.is_some() {
            paths.insert(format!("/rest/v1/{}/{{id}}", t.name), json!({
                "parameters": [
                    {"name": "id", "in": "path", "required": true, "schema": {"type": "string"}},
                ],
                "get": {
                    "tags": [t.name],
                    "summary": about(Operation::Get, "Get one"),
                    "operationId": format!("get_{}", t.name),
                    "parameters": asked(&shape),
                    "responses": answer("200", row.clone()),
                },
                "patch": {
                    "tags": [t.name],
                    "summary": about(Operation::Update, "Change"),
                    "operationId": format!("update_{}", t.name),
                    "requestBody": body(json!({"type": "object", "properties": fields(&written)})),
                    "responses": answer("200", row),
                },
                "delete": {
                    "tags": [t.name],
                    "summary": about(Operation::Delete, "Delete"),
                    "operationId": format!("delete_{}", t.name),
                    "responses": {
                        "204": {"description": "Gone"},
                        "default": {"$ref": "#/components/responses/Error"},
                    },
                },
            }));
        }
    }
    json!({
        "openapi": "3.0.3",
        "info": {"title": "Data API", "version": env!("CARGO_PKG_VERSION")},
        "servers": [{"url": app.settings.public_url}],
        "security": [{"key": []}, {"key": [], "user": []}],
        "paths": paths,
        "components": {
            "schemas": schemas,
            "securitySchemes": {
                "key": {"type": "apiKey", "in": "header", "name": "apikey"},
                "user": {"type": "http", "scheme": "bearer"},
            },
            "responses": {
                "Error": {
                    "description": "It did not work",
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "properties": {
                                    "error": {"type": "string"},
                                    "message": {"type": "string"},
                                },
                            },
                        },
                    },
                },
            },
        },
    })
}
