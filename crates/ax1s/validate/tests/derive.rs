//! What the macro writes, seen from the outside.
#![cfg(feature = "derive")]

use ax1s_core::Kind;
use ax1s_validate::Validate;
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::BTreeMap;

fn details(value: &impl Validate) -> Value {
    match value.validate() {
        Ok(()) => json!({}),
        Err(error) => error.details_ref().cloned().unwrap(),
    }
}

fn read<T: for<'a> Deserialize<'a>>(value: Value) -> T {
    serde_json::from_value(value).unwrap()
}

#[derive(Deserialize, Validate)]
#[serde(rename_all = "camelCase")]
struct NewUser {
    #[check(len(2..=50))]
    full_name: String,
    #[check(email)]
    email: String,
    #[check(range(18..=120))]
    age: u8,
    #[check(url)]
    website: Option<String>,
    #[check(required, range(0.5..))]
    height: Option<f64>,
    #[check(nested)]
    address: Address,
    #[check(len(1..=5), each(nested))]
    phones: Vec<Phone>,
    #[check(with(not_taken))]
    #[serde(rename = "login", default)]
    username: String,
    #[check(each(len(..=3), alphanumeric))]
    #[serde(default)]
    tags: Option<Vec<String>>,
}

#[derive(Deserialize, Validate)]
struct Address {
    #[check(required)]
    city: String,
}

#[derive(Deserialize, Validate)]
struct Phone {
    #[check(starts_with("+"))]
    number: String,
}

fn not_taken(name: &str) -> Result<(), String> {
    if name == "admin" {
        Err(format!("{name} is taken."))
    } else {
        Ok(())
    }
}

#[test]
fn everything_wrong_comes_back_at_once() {
    let user: NewUser = read(json!({
        "fullName": "é", "email": "ada", "age": 17, "website": "nope", "address": { "city": " " },
        "phones": [{ "number": "+1" }, { "number": "2" }], "login": "admin", "tags": ["ok", "a-bcd"]
    }));
    let error = user.validate().unwrap_err();
    assert_eq!((error.kind(), error.code_str()), (Kind::Invalid, "invalid"));
    assert_eq!(error.message(), "Some fields are not right.");
    assert_eq!(
        error.body()["details"],
        json!({
            "fullName": ["Must be 2 to 50 characters."],
            "email": ["This is not an email address."],
            "age": ["Must be 18 to 120."],
            "website": ["This is not a web address."],
            "height": ["This is required."],
            "address.city": ["This is required."],
            "phones.1.number": ["Must start with \"+\"."],
            "login": ["admin is taken."],
            "tags.1": ["Must be at most 3 characters.", "Use only letters and digits."],
        })
    );
}

#[test]
fn what_is_right_or_missing_passes() {
    let user: NewUser = read(json!({
        "fullName": "Ada", "email": "ada@example.com", "age": 36, "height": 1.65,
        "address": { "city": "London" }, "phones": [{ "number": "+44" }]
    }));
    assert_eq!(details(&user), json!({}));
}

const SAY: &str = "Pick another.";

#[derive(Validate)]
struct Texts {
    #[check(len(8..), message = "Too short.")]
    #[check(contains("!"), ends_with("?"))]
    password: String,
    #[check(matches(password))]
    r#repeat: Option<String>,
    #[check(one_of("card", "cash"), with(|text: &str| text != "x"), message = SAY)]
    payment: &'static str,
    #[check(each(ip, message = "Not one of ours."))]
    servers: [String; 2],
    #[check(trimmed, not_blank, uuid)]
    id: Box<str>,
    #[check(len(6))]
    code: String,
}

#[test]
fn messages_can_be_replaced_and_fields_compared() {
    let texts = |repeat: Option<&str>| Texts {
        password: "secret".into(),
        repeat: repeat.map(Into::into),
        payment: "x",
        servers: ["::1".into(), "x".into()],
        id: " ".into(),
        code: "12345".into(),
    };
    assert_eq!(
        details(&texts(Some("other"))),
        json!({
            "password": ["Too short.", "Must contain \"!\".", "Must end with \"?\"."],
            "repeat": ["Must be the same as password."],
            "payment": ["Pick another."],
            "servers.1": ["Not one of ours."],
            "id": ["Must not start or end with a space.", "Must not be blank.", "This is not a UUID."],
            "code": ["Must be exactly 6 characters."],
        })
    );
    assert!(details(&texts(None)).get("repeat").is_none());
}

#[derive(Validate)]
struct Email(#[check(email)] String);

#[derive(Validate)]
struct Page<T> {
    #[check(nested)]
    items: Vec<T>,
    #[check(nested)]
    next: Option<Box<Page<T>>>,
    #[check(each(nested))]
    named: BTreeMap<String, T>,
}

#[test]
fn newtypes_generics_and_types_in_themselves() {
    assert_eq!(
        details(&Email("x".into())),
        json!({ "value": ["This is not an email address."] })
    );
    let page = |next| Page {
        items: vec![Email("a@b.io".into()), Email("x".into())],
        next,
        named: BTreeMap::from([("ada".into(), Email("y".into()))]),
    };
    let found = details(&page(Some(Box::new(page(None)))));
    let paths: Vec<_> = found.as_object().unwrap().keys().collect();
    assert_eq!(
        paths,
        ["items.1", "named.ada", "next.items.1", "next.named.ada"]
    );
}

#[derive(Validate, Deserialize)]
#[serde(rename_all = "snake_case", rename_all_fields = "kebab-case")]
enum Payment {
    BankCard {
        #[check(len(4))]
        last_digits: String,
    },
    Voucher(#[check(not_blank)] String),
    Pair(u8, #[check(range(1..))] u8),
    #[allow(dead_code)]
    Cash,
}

#[derive(Validate, Deserialize)]
#[serde(tag = "type")]
enum Event {
    Paid {
        #[check(range(1..))]
        amount: u32,
    },
}

#[test]
fn enums_use_the_names_that_were_sent() {
    let card = read::<Payment>(json!({ "bank_card": { "last-digits": "1" } }));
    assert_eq!(
        details(&card),
        json!({ "bank_card.last-digits": ["Must be exactly 4 characters."] })
    );
    assert_eq!(
        details(&Payment::Voucher("".into())),
        json!({ "voucher": ["Must not be blank."] })
    );
    assert_eq!(
        details(&Payment::Pair(0, 0)),
        json!({ "pair.1": ["Must be at least 1."] })
    );
    assert_eq!(details(&Payment::Cash), json!({}));
    let event = read::<Event>(json!({ "type": "Paid", "amount": 0 }));
    assert_eq!(
        details(&event),
        json!({ "amount": ["Must be at least 1."] })
    );
}

#[derive(Validate, Deserialize)]
#[check(with(Booking::in_order))]
struct Booking {
    from: u32,
    until: u32,
    #[serde(flatten)]
    #[check(nested)]
    place: Address,
}

impl Booking {
    fn in_order(&self) -> ax1s_core::Result {
        match self.from < self.until {
            true => Ok(()),
            false => Err(ax1s_core::Error::invalid("It ends before it starts.")),
        }
    }
}

#[test]
fn the_whole_struct_and_flat_fields() {
    let booking = read::<Booking>(json!({ "from": 2, "until": 1, "city": "" }));
    assert_eq!(
        details(&booking),
        json!({ "value": ["It ends before it starts."], "city": ["This is required."] })
    );
}

#[cfg(feature = "regex")]
#[test]
fn patterns_fit_the_whole_text() {
    #[derive(Validate)]
    struct Slug(#[check(pattern("[a-z]+|[0-9]+"))] &'static str);

    assert!(Slug("abc").validate().is_ok());
    for bad in ["abc1", "1a", "abc\n", ""] {
        assert!(Slug(bad).validate().is_err(), "{bad:?}");
    }
}
