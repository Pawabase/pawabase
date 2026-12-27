//! How someone showed who they are.

use serde::{Deserialize, Serialize};

/// How someone showed who they are.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
#[non_exhaustive]
pub enum Proof {
    /// A password.
    Password,
    /// A code or link sent to an address of theirs.
    Sent,
    /// A code from an authenticator app.
    App,
    /// A recovery code.
    Recovery,
    /// A passkey, unlocked with a finger, a face or a PIN: two proofs in one.
    Passkey,
    /// A security key that was only touched.
    Touch,
    /// Another service, such as `google`.
    Provider(String),
    /// Another device of theirs, that was signed in.
    Device,
    /// Anything else.
    Other(String),
}

/// What a proof is good for. Two of the same kind are no better than one: whoever has the phone has
/// both the app and the codes that were kept with it.
#[derive(PartialEq)]
enum Shows {
    /// They know something.
    Knows,
    /// They hold a device.
    Has,
    /// They read what is sent to them.
    Reads,
    /// Someone else says who they are.
    Told,
    /// What you say it is.
    Yours,
}

impl Proof {
    fn shows(&self) -> Shows {
        match self {
            Self::Password => Shows::Knows,
            Self::App | Self::Recovery | Self::Passkey | Self::Touch => Shows::Has,
            Self::Sent => Shows::Reads,
            Self::Provider(_) | Self::Device => Shows::Told,
            Self::Other(_) => Shows::Yours,
        }
    }

    /// Whether these are proofs of two kinds. A password and a code are, an app and a recovery
    /// code are not, and a passkey is two in one.
    ///
    /// ```
    /// use ax1s_auth::Proof;
    /// assert!(Proof::two(&[Proof::Password, Proof::App]));
    /// assert!(Proof::two(&[Proof::Passkey]));
    /// assert!(!Proof::two(&[Proof::App, Proof::Recovery]));
    /// ```
    pub fn two(proofs: &[Proof]) -> bool {
        proofs.contains(&Self::Passkey)
            || proofs.first().is_some_and(|first| {
                let first = first.shows();
                proofs.iter().any(|proof| proof.shows() != first)
            })
    }
}
