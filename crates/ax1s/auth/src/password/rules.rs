//! What a new password has to be like.

use ax1s_core::{Error, Result};

/// What a new password has to be like: long, and not one that is tried first. There is no rule for
/// capitals, digits and signs, which only leads to `Password1!`.
#[derive(Debug, Clone)]
pub struct Rules {
    least: usize,
}

/// What people choose most, as it is after [`plain`].
const COMMON: &[&str] = &[
    "password",
    "passwort",
    "passord",
    "motdepasse",
    "contrasena",
    "senha",
    "qwerty",
    "qwertyuiop",
    "qwertz",
    "azerty",
    "asdfgh",
    "asdfghjkl",
    "zxcvbn",
    "zxcvbnm",
    "qazwsx",
    "qazwsxedc",
    "iloveyou",
    "letmein",
    "welcome",
    "monkey",
    "dragon",
    "football",
    "baseball",
    "basketball",
    "sunshine",
    "princess",
    "superman",
    "batman",
    "starwars",
    "pokemon",
    "master",
    "shadow",
    "michael",
    "jordan",
    "ashley",
    "jessica",
    "charlie",
    "daniel",
    "trustno",
    "whatever",
    "administrator",
    "admin",
    "root",
    "changeme",
    "default",
    "secret",
    "supersecret",
    "freedom",
    "computer",
    "internet",
    "samsung",
    "google",
    "facebook",
    "liverpool",
    "chelsea",
    "arsenal",
    "barcelona",
    "summer",
    "winter",
    "spring",
    "autumn",
    "january",
    "december",
    "access",
    "login",
    "hello",
    "helloworld",
    "testing",
    "test",
    "abc",
    "abcdef",
    "abcdefgh",
    "abcdefghijkl",
    "passwordpassword",
    "correcthorsebatterystaple",
    "jesus",
    "blessed",
    "blessing",
    "cheese",
    "killer",
    "pepper",
    "ginger",
    "hunter",
    "ranger",
    "soccer",
    "hockey",
    "mustang",
    "ferrari",
];

impl Default for Rules {
    fn default() -> Self {
        Self::new()
    }
}

impl Rules {
    /// At least ten letters.
    pub fn new() -> Self {
        Self { least: 10 }
    }

    /// At least this many letters. Below 8 is not possible.
    pub fn least(mut self, letters: usize) -> Self {
        self.least = letters.max(8);
        self
    }

    /// Looks at one. `about` is what is known of the user, such as their name and e-mail.
    ///
    /// ```
    /// use ax1s_auth::Rules;
    /// let rules = Rules::new();
    /// assert!(rules.check("lamp river seven", &["ada@example.com"]).is_ok());
    /// for bad in ["short", "P@ssw0rd2026!", "ada-example-1", "aaaaaaaaaaaa", "1234567890"] {
    ///     assert!(rules.check(bad, &["ada@example.com"]).is_err(), "{bad}");
    /// }
    /// ```
    pub fn check(&self, password: &str, about: &[&str]) -> Result {
        let weak = |message: String| Err(Error::invalid(message).code("weak_password"));
        if password.chars().count() < self.least {
            return weak(format!("Use at least {} letters.", self.least));
        }
        if password.len() > 1024 {
            return weak("This password is too long.".into());
        }
        if steps(password) {
            return weak(
                "This password is too easy to guess: its letters follow a pattern.".into(),
            );
        }
        let plain = plain(password);
        if COMMON.contains(&plain.as_str()) {
            return weak("This password is one of the first that others try.".into());
        }
        let mut words = about.iter().flat_map(|text| text.split(|c: char| !c.is_alphanumeric()));
        // What is left without their name has to be enough by itself.
        let rest = words.try_fold(password.to_lowercase(), |rest, word| {
            let word = word.to_lowercase();
            if word.chars().count() < 3 || !rest.contains(&word) {
                return Ok(rest);
            }
            let rest = rest.replace(&word, "");
            if rest.chars().count() < 6 { Err(()) } else { Ok(rest) }
        });
        match rest {
            Ok(_) => Ok(()),
            Err(()) => weak("Leave your name and e-mail out of the password.".into()),
        }
    }
}

/// `P@ssw0rd2026!` is `password`.
fn plain(password: &str) -> String {
    let text = password.to_lowercase();
    let text = text.trim_matches(|c: char| !c.is_alphabetic() && !matches!(c, '@' | '$'));
    let letters = text.chars().filter_map(|c| match c {
        '@' | '4' => Some('a'),
        '0' => Some('o'),
        '1' | '!' => Some('i'),
        '3' => Some('e'),
        '$' | '5' => Some('s'),
        '7' => Some('t'),
        _ => c.is_alphabetic().then_some(c),
    });
    letters.collect()
}

/// `aaaaaaaaaa`, `1234567890`, `abababab`: most letters follow from those before.
fn steps(password: &str) -> bool {
    let letters: Vec<i64> =
        password.to_lowercase().chars().map(|c| i64::from(u32::from(c))).collect();
    let follows = |i: &usize| {
        let i = *i;
        let step = letters[i] - letters[i - 1];
        (step.abs() <= 1 && step == letters[i - 1] - letters[i - 2])
            || letters[i] == letters[i - 2]
            || (letters[i], letters[i - 1]) == (i64::from(b'0'), i64::from(b'9'))
    };
    let count = (2..letters.len()).filter(follows).count();
    letters.len() > 2 && count * 3 >= (letters.len() - 2) * 2
}
