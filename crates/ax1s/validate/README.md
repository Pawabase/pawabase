# ax1s-validate

Checks input and says everything that is wrong at once.

```sh
cargo add ax1s-validate
```

```rust
use ax1s_validate::Validate;
use serde::Deserialize;

#[derive(Deserialize, Validate)]
struct NewUser {
    #[check(len(2..=50))]
    name: String,

    #[check(email)]
    email: String,

    #[check(range(18..=120))]
    age: u8,

    #[check(url)]                         // checked only when it is there
    website: Option<String>,

    #[check(nested)]
    address: Address,

    #[check(len(1..=5), each(nested))]
    phones: Vec<Phone>,

    #[check(with(not_taken_word))]        // your own function
    username: String,
}

#[derive(Deserialize, Validate)]
struct Address {
    #[check(required)]
    city: String,
}

#[derive(Deserialize, Validate)]
struct Phone {
    #[check(starts_with("+"), len(8..=16))]
    number: String,
}

fn not_taken_word(name: &str) -> Result<(), &'static str> {
    if name == "admin" { Err("This name is taken.") } else { Ok(()) }
}

# fn save(user: NewUser) -> ax1s_core::Result {
user.validate()?;
# Ok(()) }
```

The error is an `ax1s_core::Error` of kind `Invalid` (HTTP 400). Its body:

```json
{
  "error": "invalid",
  "message": "Some fields are not right.",
  "details": {
    "email": ["This is not an email address."],
    "address.city": ["This is required."],
    "phones.0.number": ["Must start with \"+\"."]
  }
}
```

In [`ax1s-http`](../http), `#[derive(Input)]` does the same for what comes with a request, and checks it before your code runs.

## Checks

| Check | What is right |
|---|---|
| `required` | Not `None`, not an empty list, not blank text |
| `len(2..=50)`, `len(6)` | So many characters, or items of a list or map |
| `range(18..=120)`, `range(0.0..1.0)` | A number in this range, or anything else that has an order |
| `email` | `name@example.com` |
| `url` | Starts with `http://` or `https://`, with a real host, and without a name or password |
| `ip`, `uuid` | An IPv4 or IPv6 address, a UUID with hyphens |
| `alphanumeric` | Only letters and digits, of any language |
| `trimmed`, `not_blank` | No space at the ends, more than spaces |
| `starts_with("a")`, `ends_with("a")`, `contains("a")` | Has this text there |
| `one_of("a", "b")` | One of these texts |
| `matches(password)` | The same text as the field `password` |
| `pattern("[a-z]+")` | The whole text fits. Needs the feature `regex`; a wrong expression does not compile |
| `with(function)` | Your `fn(&T)` says so, with `bool`, `Result<(), &str>`, `Result<(), String>` or `ax1s_core::Result` |
| `nested` | What is inside is right. For a type with `Validate`, or a list or map of them |
| `each(email, len(..=80))` | Every item is right |

**`None` passes everything but `required`.** For an `Option<String>`, `required` only means "not
`None`": write `required, not_blank` to refuse `""` as well. Empty text passes `alphanumeric`.

## Your own words

`message` replaces the text of the checks in the same `#[check(...)]`.

```rust
# use ax1s_validate::Validate;
#[derive(Validate)]
struct Password {
    #[check(len(12..), message = "Use at least 12 characters.")]
    #[check(pattern(".*[0-9].*"), message = "Put a digit in it.")]
    password: String,

    #[check(matches(password))]
    repeat: String,
}
```

## Several fields together

```rust
# use ax1s_validate::Validate;
#[derive(Validate)]
#[check(with(in_order))]
struct Booking {
    from: u32,
    until: u32,
}

fn in_order(booking: &Booking) -> Result<(), &'static str> {
    if booking.from < booking.until { Ok(()) } else { Err("It ends before it starts.") }
}
```

Its message is found under `value`, because it belongs to no field. To put it at a field, write the
trait by hand, as below.

## Names

Errors use the names that were sent. `serde`'s `rename`, `rename_all`, `rename_all_fields`,
`flatten`, `transparent` and the tags of enums are followed. Variants of an enum have checks on their
fields like a struct. In `struct Email(#[check(email)] String)` the text has no name of its own, so a
wrong one inside `user.email` is found at `user.email`.

## Without the macro

`default-features = false` leaves the macro and its dependencies out.

```rust
use ax1s_validate::{Checker, Validate};

struct Booking { from: u32, until: u32, guests: Vec<String> }

impl Validate for Booking {
    fn check(&self, c: &mut Checker) {
        c.field("guests", &self.guests).len(1..=3).each(|guest| {
            guest.trimmed().len(1..=40);
        });
        if self.until <= self.from {
            c.field("until", &self.until).fail("Must be after the start.");
        }
    }
}
```

Your own text types get all text checks by implementing `Text`.

## Limits

- At most 100 messages are kept for one value, so a huge list of wrong items does not become a huge
  answer.
- An email address is checked by its form. Whether it exists, only a message to it can tell.
- Checks are not async. Look into your database after `validate`.
- Messages are in English unless you write your own.

An example that runs: `cargo run -p ax1s-validate --example signup`.
