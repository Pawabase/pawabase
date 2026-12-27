//! All of it together, for apps with `ax1s-http`.

mod guard;
mod settings;
mod signed;
mod site;
mod visit;
mod who;
#[cfg(feature = "oauth")]
mod with_others;

pub use guard::Guard;
pub use settings::Settings;
pub use signed::{SignIn, SignedIn, SignedOut};
pub use visit::Visit;
pub use who::{By, Halfway, Who};

#[cfg(feature = "oauth")]
use crate::OAuth;
#[cfg(feature = "password")]
use crate::Passwords;
use crate::{
    ApiKeys, Codes, Key, Links, Pairing, Passkeys, Proof, Recovery, Refresh, Session, Sessions,
    SigningKey, Throttle, Tokens, Totp,
    secret::encode,
    store::{after, now},
};
use ax1s_core::{Error, OrError, Result};
use ax1s_http::Uri;
use site::Site;
use std::{ops::Deref, sync::Arc, time::Duration};

/// Everything for signing in, ready to share with an app.
///
/// ```no_run
/// # async fn run(db: ax1s_db::Db) -> ax1s_core::Result {
/// use ax1s_auth::{Auth, Key, Store, Who, settings};
/// use ax1s_http::{Axis, get, options};
///
/// #[get("/me")]
/// async fn me(who: Who) -> String {
///     format!("You are {}", who.id())
/// }
///
/// let auth = Auth::new(settings! {
///     key: Key::env("APP_KEY")?,
///     store: Store::db(&db).await?,
///     url: "https://example.com",
/// })?;
/// Axis::new(options! { routes: [me], share: [auth] }).listen("0.0.0.0:3000").await
/// # }
/// ```
///
/// Each part is a field: `auth.passwords`, `auth.codes`, `auth.passkeys`, … A clone is the same.
#[derive(Clone)]
pub struct Auth(Arc<Parts>);

/// The parts of an [`Auth`].
#[non_exhaustive]
pub struct Parts {
    /// Passwords.
    #[cfg(feature = "password")]
    pub passwords: Passwords,
    /// Who is signed in, and where.
    pub sessions: Sessions,
    /// Codes that are sent to someone.
    pub codes: Codes,
    /// Links that work once.
    pub links: Links,
    /// Authenticator apps.
    pub totp: Totp,
    /// Codes on paper.
    pub recovery: Recovery,
    /// Passkeys.
    pub passkeys: Passkeys,
    /// API keys.
    pub keys: ApiKeys,
    /// Signed tokens.
    pub tokens: Tokens,
    /// Signed tokens and how to get the next.
    pub refresh: Refresh,
    /// Devices without a keyboard.
    pub pairing: Pairing,
    /// Other services.
    #[cfg(feature = "oauth")]
    pub oauth: OAuth,
    pair: Throttle,
    account: Throttle,
    place: Throttle,
    site: Site,
}

impl Deref for Auth {
    type Target = Parts;

    fn deref(&self) -> &Parts {
        &self.0
    }
}

/// A guess that was counted. Say when it was right.
#[must_use = "call `right` when it was, or the next one waits longer"]
pub struct Guess<'a> {
    auth: &'a Auth,
    pair: String,
}

impl Guess<'_> {
    /// It was right: this person starts anew.
    pub async fn right(self) -> Result {
        self.auth.pair.reset(&self.pair).await
    }
}

impl Auth {
    /// Puts it together. See [`settings!`](crate::settings).
    pub fn new(settings: Settings) -> Result<Self> {
        let need = |name: &str| Error::internal(format!("ax1s-auth needs `{name}` in settings!."));
        let key = settings.key.ok_or_else(|| need("key"))?;
        let store = settings.store.ok_or_else(|| need("store"))?;
        let url = settings.url.ok_or_else(|| need("url"))?;
        let url = url.trim_end_matches('/').to_owned();
        let parsed: Uri = url.parse()?;
        let (host, scheme) = (parsed.host().unwrap_or_default(), parsed.scheme_str());
        let secure = scheme == Some("https");
        let local = matches!(host, "localhost" | "127.0.0.1" | "[::1]");
        if host.is_empty() || !(secure || scheme == Some("http") && local) || parsed.path() != "/" {
            return Err(Error::internal(format!(
                "`url: {url:?}` has to be like \"https://example.com\", or \"http://localhost:3000\"."
            )));
        }
        let domain = settings.domain.unwrap_or_else(|| host.into());
        let name = settings.name.unwrap_or_else(|| domain.clone());
        let mut origins = vec![url.clone()];
        origins.extend(settings.origins.iter().map(|one| one.trim_end_matches('/').to_owned()));

        let mut sessions = Sessions::new(&store);
        let stay = settings.stay.unwrap_or(Duration::from_secs(30 * 24 * 3600));
        sessions = sessions.stay(stay);
        if let Some(idle) = settings.idle {
            sessions = sessions.idle(idle);
        }
        let cookie = settings.cookie.unwrap_or_else(|| "session".into());
        // With these names, the browser itself sees to it that no other site can set the cookie.
        let cookie = match (secure, settings.subdomains) {
            (true, false) => format!("__Host-{cookie}"),
            (true, true) => format!("__Secure-{cookie}"),
            _ => cookie,
        };

        let tokens = match settings.signing {
            Some(signing) => Tokens::new(&url, signing),
            None => tokens(&url, &key)?,
        };
        Ok(Self(Arc::new(Parts {
            #[cfg(feature = "password")]
            passwords: settings.passwords.unwrap_or_default(),
            codes: Codes::new(&store, &key),
            links: Links::new(&store),
            totp: Totp::new(&store, &key, &name),
            recovery: Recovery::new(&store, &key),
            passkeys: Passkeys::new(&store, &domain, &name).origins(origins.clone()),
            keys: ApiKeys::new(&store, settings.api_keys.as_deref().unwrap_or("key")),
            refresh: Refresh::new(&store, &key, &tokens),
            pairing: Pairing::new(&store),
            #[cfg(feature = "oauth")]
            oauth: {
                let callback = settings.callback.as_deref().unwrap_or("/sign-in/callback");
                OAuth::new(&store, &format!("{url}{callback}"), settings.providers)?
            },
            pair: Throttle::new(&store, "guess", 10, "15m"),
            account: Throttle::new(&store, "guess-account", 100, "1h"),
            place: Throttle::new(&store, "guess-place", 100, "15m"),
            site: Site {
                origins,
                cookie,
                cookie_domain: settings.subdomains.then_some(domain),
                secure,
                stay,
                ip_header: settings.ip_header,
            },
            tokens,
            sessions,
        })))
    }

    /// Counts a guess, before you look at a password or a code. There are ten in 15 minutes for
    /// one account from one address, and more for an account or an address alone.
    ///
    /// ```no_run
    /// # async fn run(auth: ax1s_auth::Auth, visit: ax1s_auth::Visit) -> ax1s_core::Result {
    /// let guess = auth.guess("ada@example.com", &visit).await?;
    /// // … when the password is right:
    /// guess.right().await?;
    /// # Ok(()) }
    /// ```
    pub async fn guess(&self, account: &str, visit: &Visit) -> Result<Guess<'_>> {
        let place = visit.place();
        self.place.hit(&place).await?;
        let pair = format!("{account} {place}");
        self.pair.hit(&pair).await?;
        self.account.hit(account).await?;
        Ok(Guess { auth: self, pair })
    }

    /// Signs someone in who showed who they are. If they have an authenticator app, and this was
    /// not proof enough, they are [`Halfway`] in, until [`Auth::prove`].
    ///
    /// ```no_run
    /// # async fn run(auth: ax1s_auth::Auth, visit: ax1s_auth::Visit) -> ax1s_core::Result<ax1s_auth::SignedIn> {
    /// # use ax1s_auth::Proof;
    /// auth.sign_in(42, Proof::Password, &visit).grants(["posts:*"]).await
    /// # }
    /// ```
    pub fn sign_in(&self, user: impl ToString, proof: Proof, visit: &Visit) -> SignIn {
        let mut session = Session::of(user);
        session.proofs.push((proof, session.created));
        session.ip = visit.ip.map(|ip| ip.to_string());
        session.agent.clone_from(&visit.agent);
        SignIn { auth: self.clone(), session, second: None }
    }

    /// Someone who is signed in, or halfway, showed something more. They get a new token, and
    /// the one from before is over.
    pub async fn prove(&self, session: &Session, proof: Proof) -> Result<SignedIn> {
        let now = now();
        let changed = self.sessions.renew(&session.id, |session| {
            session.proofs.retain(|(shown, _)| *shown != proof);
            session.proofs.push((proof.clone(), now));
            session.pending &= !session.two();
        });
        let (session, token) = changed.await?;
        Ok(SignedIn::new(self, session, token))
    }

    /// Signs someone out here, whatever they came with.
    pub async fn sign_out(&self, who: &Who) -> Result<SignedOut> {
        match who.by() {
            By::Session(session) => drop(self.sessions.end(&session.user, &session.id).await?),
            By::Token(claims) => {
                if let Some(id) = claims.get::<String>("sid") {
                    self.refresh.end(&id).await?;
                }
            }
            By::Key(_) => {
                return Err(Error::invalid("An API key cannot sign out. Remove it instead."));
            }
        }
        Ok(SignedOut::new(self))
    }

    /// Signs someone out everywhere, except where they are now if you give `who`. For a new
    /// password. API keys stay.
    pub async fn sign_out_everywhere(
        &self,
        user: impl ToString,
        except: Option<&Who>,
    ) -> Result<usize> {
        let user = user.to_string();
        let here = except.and_then(|who| who.session().ok()).map(|session| &*session.id);
        let count = self.sessions.end_all(&user, here).await?;
        Ok(count + self.refresh.end_all(&user).await?)
    }

    /// Lets someone of your team see the app as a user does. `who.actor()` says who it really is.
    /// It ends after an hour. Look first whether they may: `who.need("users:act-as")?`.
    pub async fn act_as(&self, who: &Who, user: impl ToString, visit: &Visit) -> Result<SignedIn> {
        let mut session = Session::of(user);
        if who.actor().is_some() {
            return Err(Error::forbidden("You are acting as someone already."));
        }
        session.actor = Some(who.id().into());
        session.ip = visit.ip.map(|ip| ip.to_string());
        session.agent.clone_from(&visit.agent);
        session.until = Some(after(Duration::from_secs(3600)));
        let (session, token) = self.sessions.start(session).await?;
        Ok(SignedIn::new(self, session, token))
    }
}

/// Signs with a secret made from the key of the app.
fn tokens(url: &str, key: &Key) -> Result<Tokens> {
    let mut keys = key.macs("tokens", &[]).map(|secret| SigningKey::shared(&encode(&secret)));
    let first = keys.next().or_unavailable("There is no key.")??;
    keys.try_fold(Tokens::new(url, first), |tokens, key| Ok(tokens.older(key?)))
}
