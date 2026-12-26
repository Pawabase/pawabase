//! Every address of the sign-in part, in one table.
//!
//! Who may ask is in each handler's arguments. `Open` is anyone, `Ctx` anyone with the project's
//! key, and `Admin` a secret key or a person in Studio. A handler that is about someone's own
//! account calls `svc.me`, which wants a session that still goes on.

mod email;
mod guests;
mod links;
mod manage;
mod me;
mod mfa;
mod oauth;
mod orgs;
mod passkeys;
mod sessions;
mod settings;
mod signup;
mod studio;
mod token;

use std::sync::Arc;

use axum::{
    Router,
    routing::{delete, get, patch, post, put},
};
use kernel::App;

/// The address table.
pub fn router() -> Router<Arc<App>> {
    Router::new()
        // what an app needs before anyone signed in
        .route("/auth/v1/settings", get(settings::settings))
        .route("/auth/v1/token-keys/jwks", get(settings::jwks))
        // new accounts and guests
        .route("/auth/v1/signup", post(signup::sign_up))
        .route("/auth/v1/anonymous", post(guests::anonymous))
        .route("/auth/v1/anonymous/upgrade", post(guests::upgrade))
        // tokens
        .route("/auth/v1/token", post(token::token))
        .route("/auth/v1/logout", post(token::log_out))
        // one's own account
        .route("/auth/v1/user", get(me::me).patch(me::change_me))
        .route("/auth/v1/sessions", get(sessions::my_sessions))
        .route("/auth/v1/sessions/{id}", delete(sessions::end_session))
        .route("/auth/v1/history", get(sessions::my_history))
        // mails, and what their links and codes do
        .route("/auth/v1/verify/request", post(email::ask_verify))
        .route("/auth/v1/verify", post(email::verify))
        .route("/auth/v1/recover", post(email::ask_recovery))
        .route("/auth/v1/recover/confirm", post(email::recover))
        .route("/auth/v1/magic-link", post(email::ask_magic))
        .route("/auth/v1/magic-link/verify", post(email::magic))
        .route("/auth/v1/email-code", post(email::ask_code))
        .route("/auth/v1/email-code/verify", post(email::code))
        .route("/auth/v1/email/confirm", post(email::confirm_change))
        .route("/auth/v1/links/{kind}", get(links::open).post(links::press))
        // other people's sign-ins: Google, GitHub and so on
        .route(
            "/auth/v1/authorize/{provider}",
            get(oauth::start).post(oauth::start_link),
        )
        .route(
            "/auth/v1/callback/{provider}",
            get(oauth::back).post(oauth::back_form),
        )
        .route("/auth/v1/token/exchange", post(oauth::exchange))
        .route("/auth/v1/identities/link", post(oauth::link))
        .route("/auth/v1/identities/{id}", delete(oauth::unlink))
        // the second step
        .route("/auth/v1/mfa", get(mfa::status))
        .route("/auth/v1/mfa/totp/enroll", post(mfa::enroll))
        .route("/auth/v1/mfa/totp/verify", post(mfa::confirm))
        .route("/auth/v1/mfa/email/enroll", post(mfa::enroll_email))
        .route("/auth/v1/mfa/verify", post(mfa::step_up))
        .route("/auth/v1/mfa/challenge", post(mfa::send_code))
        .route("/auth/v1/mfa/setup/start", post(mfa::setup_start))
        .route("/auth/v1/mfa/setup/complete", post(mfa::setup_complete))
        .route("/auth/v1/mfa/disable", post(mfa::disable))
        .route("/auth/v1/mfa/recovery-codes", post(mfa::new_recovery_codes))
        // passkeys
        .route("/auth/v1/passkeys", get(passkeys::own::list))
        .route("/auth/v1/passkeys/{id}", delete(passkeys::own::remove))
        .route(
            "/auth/v1/passkeys/register/options",
            post(passkeys::own::begin),
        )
        .route(
            "/auth/v1/passkeys/register/verify",
            post(passkeys::own::add),
        )
        .route(
            "/auth/v1/passkeys/authenticate/options",
            post(passkeys::sign_in::ask),
        )
        .route(
            "/auth/v1/passkeys/authenticate/verify",
            post(passkeys::sign_in::sign_in),
        )
        // organizations
        .route(
            "/auth/v1/orgs",
            get(orgs::organizations::list).post(orgs::organizations::create),
        )
        .route(
            "/auth/v1/orgs/{slug}",
            get(orgs::organizations::read)
                .patch(orgs::organizations::update)
                .delete(orgs::organizations::delete),
        )
        // their members
        .route("/auth/v1/orgs/{slug}/members", get(orgs::members::members))
        .route(
            "/auth/v1/orgs/{slug}/members/{user}",
            put(orgs::members::set_role).delete(orgs::members::remove_member),
        )
        .route(
            "/auth/v1/orgs/{slug}/transfer",
            post(orgs::members::transfer),
        )
        // their roles
        .route("/auth/v1/orgs/{slug}/roles", get(orgs::roles::roles))
        .route(
            "/auth/v1/orgs/{slug}/roles/{key}",
            put(orgs::roles::save_role).delete(orgs::roles::delete_role),
        )
        .route(
            "/auth/v1/orgs/{slug}/permissions",
            get(orgs::roles::permissions),
        )
        // invitations
        .route(
            "/auth/v1/orgs/{slug}/invitations",
            get(orgs::invitations::invitations).post(orgs::invitations::invite),
        )
        .route(
            "/auth/v1/orgs/{slug}/invitations/{id}",
            delete(orgs::invitations::revoke),
        )
        .route(
            "/auth/v1/invitations/accept",
            post(orgs::invitations::accept),
        )
        // teams
        .route(
            "/auth/v1/orgs/{slug}/teams",
            get(orgs::teams::teams).post(orgs::teams::create_team),
        )
        .route(
            "/auth/v1/orgs/{slug}/teams/{team}",
            patch(orgs::teams::update_team).delete(orgs::teams::delete_team),
        )
        .route(
            "/auth/v1/orgs/{slug}/teams/{team}/members",
            get(orgs::team_members::team_members),
        )
        .route(
            "/auth/v1/orgs/{slug}/teams/{team}/members/{user}",
            put(orgs::team_members::add_to_team).delete(orgs::team_members::remove_from_team),
        )
        // how members sign in, and what happened
        .route(
            "/auth/v1/orgs/{slug}/security",
            patch(orgs::security::security),
        )
        .route("/auth/v1/orgs/{slug}/audit", get(orgs::security::audit))
        // Studio's own sign-in
        .route("/auth/v1/studio/token", post(studio::token))
        .route("/auth/v1/studio/refresh", post(studio::refresh))
        .route("/auth/v1/studio/logout", post(studio::log_out))
        .route("/auth/v1/studio/state", get(studio::state))
        .route("/auth/v1/studio/first", post(studio::make_first))
        // for Studio and the project's servers: admins
        .route(
            "/auth/v1/manage/admins",
            get(manage::admins::list)
                .post(manage::admins::add)
                .delete(manage::admins::remove_named),
        )
        .route(
            "/auth/v1/manage/admins/{id}",
            patch(manage::admins::change).delete(manage::admins::remove),
        )
        // people
        .route(
            "/auth/v1/manage/users",
            get(manage::users::list_users).post(manage::users::create_user),
        )
        .route(
            "/auth/v1/manage/users/{id}",
            get(manage::users::read_user)
                .patch(manage::users::change_user)
                .delete(manage::users::delete_user),
        )
        .route(
            "/auth/v1/manage/users/{id}/sign-out",
            post(manage::user_access::sign_out),
        )
        .route(
            "/auth/v1/manage/users/{id}/sessions",
            get(manage::user_access::user_sessions),
        )
        .route(
            "/auth/v1/manage/users/{id}/mfa",
            delete(manage::user_access::remove_mfa),
        )
        // roles
        .route(
            "/auth/v1/manage/roles",
            get(manage::roles::list_roles).post(manage::roles::create_role),
        )
        .route(
            "/auth/v1/manage/roles/{key}",
            patch(manage::roles::change_role).delete(manage::roles::delete_role),
        )
        // settings and providers
        .route(
            "/auth/v1/manage/settings",
            get(manage::settings::read_settings).patch(manage::settings::change_settings),
        )
        .route(
            "/auth/v1/manage/providers",
            get(manage::providers::list_providers),
        )
        .route(
            "/auth/v1/manage/providers/{name}",
            put(manage::providers::save_provider).delete(manage::providers::delete_provider),
        )
        // history
        .route("/auth/v1/manage/history", get(manage::history::history))
        // emails
        .route(
            "/auth/v1/manage/templates",
            get(manage::templates::list_templates),
        )
        .route(
            "/auth/v1/manage/templates/{name}",
            get(manage::templates::read_template)
                .put(manage::templates::save_template)
                .delete(manage::templates::reset_template),
        )
        .route(
            "/auth/v1/manage/email/test",
            post(manage::templates::test_email),
        )
        // organizations
        .route("/auth/v1/manage/orgs", get(manage::orgs::list_orgs))
        .route(
            "/auth/v1/manage/orgs/{id}",
            get(manage::orgs::read_org)
                .patch(manage::orgs::change_org)
                .delete(manage::orgs::delete_org),
        )
}
