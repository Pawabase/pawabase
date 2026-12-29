//! The emails as we write them. `{{name}}` stands for a value that is filled in later.

use crate::engine::{Error, Result};

use super::fill::Template;

/// One email in parts, from which both its text and its HTML are made. An empty `button` or `after`
/// is left out.
pub struct Ours {
    pub name: &'static str,
    pub subject: &'static str,
    pub title: &'static str,
    pub words: &'static str,
    pub button: &'static str,
    pub after: &'static str,
    pub variables: &'static [&'static str],
}

impl Ours {
    /// Puts the parts together.
    pub fn template(&self) -> Template {
        let (mut text, mut html) = (
            format!("{}\n", self.words),
            format!(
                "<h1 style=\"font-size:20px;margin:0 0 12px\">{}</h1><p style=\"margin:0 0 \
                    20px\">{}</p>",
                self.title, self.words
            ),
        );
        if !self.button.is_empty() {
            text.push_str(&format!("\n{}: {{{{link}}}}\n", self.button));
            html.push_str(&format!(
                "<p style=\"margin:0 0 20px\"><a href=\"{{{{link}}}}\" \
                    style=\"display:inline-block;padding:10px 18px;border-radius:8px;\
                    background:#18181b;color:#fff;text-decoration:none\">{}</a></p>",
                self.button
            ));
        }
        if self.variables.contains(&"code") {
            text.push_str("\n{{code}}\n");
            html.push_str(
                "<p style=\"margin:0 0 20px;font-size:28px;font-weight:600;\
                    letter-spacing:4px\">{{code}}</p>",
            );
        }
        if !self.after.is_empty() {
            text.push_str(&format!("\n{}\n", self.after));
            html.push_str(&format!(
                "<p style=\"margin:0;color:#71717a;font-size:13px\">{}</p>",
                self.after
            ));
        }
        let html = format!(
            "<!doctype html><html><body style=\"margin:0;padding:32px 16px;\
                background:#fff;color:#18181b;font:15px/1.5 system-ui,sans-serif\"><div \
                style=\"max-width:460px;margin:0 auto\">{html}</div></body></html>"
        );
        Template { subject: self.subject.into(), text, html }
    }
}

/// What an email with a link may use.
const LINK: &[&str] = &["link", "token", "email", "project", "minutes"];

/// What an email with a code may use.
const CODE: &[&str] = &["code", "email", "project", "minutes"];

/// What an email that only tells something may use.
const NOTICE: &[&str] = &["email", "project", "site"];

/// Every email there is.
const OURS: [Ours; 12] = [
    Ours {
        name: "verify",
        subject: "Confirm your email address",
        title: "Confirm your email address",
        words: "Someone, we hope you, used {{email}} to make an account at {{project}}. \
            Confirm that it is yours.",
        button: "Confirm",
        after: "The link works for a day. If you did not make an account, \
            do not confirm it: nothing happens then.",
        variables: LINK,
    },
    Ours {
        name: "account_exists",
        subject: "You already have an account",
        title: "You already have an account",
        words: "Someone, we hope you, tried to sign up at {{project}} with {{email}}, \
            which already has an account. Sign in as you did before, \
            or ask for a new password.",
        button: "",
        after: "If this was not you, there is nothing to do.",
        variables: NOTICE,
    },
    Ours {
        name: "magic",
        subject: "Sign in to {{project}}",
        title: "Sign in to {{project}}",
        words: "Use this link to sign in as {{email}}.",
        button: "Sign in",
        after: "The link works once, for {{minutes}} minutes. If you did not ask for it, \
            there is nothing to do.",
        variables: LINK,
    },
    Ours {
        name: "email_code",
        subject: "{{code}} is your code for {{project}}",
        title: "Your sign-in code",
        words: "Enter this code to sign in to {{project}}:",
        button: "",
        after: "The code works once, for {{minutes}} minutes. Nobody from {{project}} will \
            ever ask you for it.",
        variables: CODE,
    },
    Ours {
        name: "mfa_code",
        subject: "{{code}} is your second step for {{project}}",
        title: "Your second step",
        words: "Enter this code to finish signing in to {{project}}:",
        button: "",
        after: "The code works once, for {{minutes}} minutes. If you are not signing in now, \
            someone has your password: change it.",
        variables: CODE,
    },
    Ours {
        name: "recovery",
        subject: "Choose a new password",
        title: "Choose a new password",
        words: "Someone, we hope you, asked for a new password for {{email}} at {{project}}.",
        button: "Choose a new password",
        after: "The link works once, for {{minutes}} minutes. If you did not ask for it, \
            your password stays as it is.",
        variables: LINK,
    },
    Ours {
        name: "email_change",
        subject: "Confirm your new email address",
        title: "Confirm your new email address",
        words: "Someone, we hope you, wants to use {{email}} for their account at \
            {{project}} from now on.",
        button: "Confirm",
        after: "The link works for a day. If this was not you, do not confirm it.",
        variables: LINK,
    },
    Ours {
        name: "email_changed",
        subject: "Your email address was changed",
        title: "Your email address was changed",
        words: "Your account at {{project}} uses another email address now, \
            and no longer {{email}}.",
        button: "",
        after: "If this was not you, get in touch with {{project}} right away.",
        variables: NOTICE,
    },
    Ours {
        name: "password_changed",
        subject: "Your password was changed",
        title: "Your password was changed",
        words: "The password of {{email}} at {{project}} was just changed.",
        button: "",
        after: "If this was not you, ask for a new password right away.",
        variables: NOTICE,
    },
    Ours {
        name: "new_device",
        subject: "New sign-in to {{project}}",
        title: "New sign-in to {{project}}",
        words: "Someone, we hope you, just signed in as {{email}} from {{device}}.",
        button: "",
        after: "If this was not you, choose a new password right away.",
        variables: &["device", "email", "project", "site"],
    },
    Ours {
        name: "invitation",
        subject: "Join {{organization}} at {{project}}",
        title: "Join {{organization}}",
        words: "You are invited to join {{organization}} at {{project}} as {{role}}. Sign in \
            as {{email}} to accept.",
        button: "See the invitation",
        after: "The invitation works for a week.",
        variables: &["link", "token", "email", "project", "organization", "role"],
    },
    Ours {
        name: "test",
        subject: "Email works",
        title: "Email works",
        words: "This is a test from {{project}}. Email is set up as it should be.",
        button: "",
        after: "",
        variables: NOTICE,
    },
];

/// The names of all emails, for Studio's list.
pub fn names() -> impl Iterator<Item = &'static str> {
    OURS.iter().map(|o| o.name)
}

/// One of them by its name, or a 404.
pub fn ours(name: &str) -> Result<&'static Ours> {
    OURS.iter()
        .find(|o| o.name == name)
        .ok_or_else(|| Error::not_found("There is no email of that name."))
}
