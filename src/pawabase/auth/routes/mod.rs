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

use ax1s_http::{Routes, routes};
use std::sync::Arc;

use crate::engine::App;

/// The address table.
pub fn router() -> Routes {
    routes![
        // what an app needs before anyone signed in
        settings::settings,
        settings::jwks,
        // new accounts and guests
        signup::sign_up,
        guests::anonymous,
        guests::upgrade,
        // tokens
        token::token,
        token::log_out,
        // one's own account
        me::me,
        me::change_me,
        sessions::my_sessions,
        sessions::end_session,
        sessions::my_history,
        // mails, and what their links and codes do
        email::ask_verify,
        email::verify,
        email::ask_recovery,
        email::recover,
        email::ask_magic,
        email::magic,
        email::ask_code,
        email::code,
        email::confirm_change,
        links::open,
        links::press,
        // other people's sign-ins: Google, GitHub and so on
        oauth::start,
        oauth::start_link,
        oauth::back,
        oauth::back_form,
        oauth::exchange,
        oauth::link,
        oauth::unlink,
        // the second step
        mfa::status,
        mfa::enroll,
        mfa::confirm,
        mfa::enroll_email,
        mfa::step_up,
        mfa::send_code,
        mfa::setup_start,
        mfa::setup_complete,
        mfa::disable,
        mfa::new_recovery_codes,
        // passkeys
        passkeys::own::list,
        passkeys::own::remove,
        passkeys::own::begin,
        passkeys::own::add,
        passkeys::sign_in::ask,
        passkeys::sign_in::sign_in,
        // organizations
        orgs::organizations::list,
        orgs::organizations::create,
        orgs::organizations::read,
        orgs::organizations::update,
        orgs::organizations::remove,
        // their members
        orgs::members::members,
        orgs::members::set_role,
        orgs::members::remove_member,
        orgs::members::transfer,
        // their roles
        orgs::roles::roles,
        orgs::roles::save_role,
        orgs::roles::delete_role,
        orgs::roles::permissions,
        // invitations
        orgs::invitations::invitations,
        orgs::invitations::invite,
        orgs::invitations::revoke,
        orgs::invitations::accept,
        // teams
        orgs::teams::teams,
        orgs::teams::create_team,
        orgs::teams::update_team,
        orgs::teams::delete_team,
        orgs::team_members::team_members,
        orgs::team_members::add_to_team,
        orgs::team_members::remove_from_team,
        // how members sign in, and what happened
        orgs::security::security,
        orgs::security::audit,
        // Studio's own sign-in
        studio::token,
        studio::refresh,
        studio::log_out,
        studio::state,
        studio::make_first,
        // for Studio and the project's servers: admins
        manage::admins::list,
        manage::admins::add,
        manage::admins::remove_named,
        manage::admins::change,
        manage::admins::remove,
        // people
        manage::users::list_users,
        manage::users::create_user,
        manage::users::read_user,
        manage::users::change_user,
        manage::users::delete_user,
        manage::user_access::sign_out,
        manage::user_access::user_sessions,
        manage::user_access::remove_mfa,
        // roles
        manage::roles::list_roles,
        manage::roles::create_role,
        manage::roles::change_role,
        manage::roles::delete_role,
        // settings and providers
        manage::settings::read_settings,
        manage::settings::change_settings,
        manage::providers::list_providers,
        manage::providers::save_provider,
        manage::providers::delete_provider,
        // history
        manage::history::history,
        // emails
        manage::templates::list_templates,
        manage::templates::read_template,
        manage::templates::save_template,
        manage::templates::reset_template,
        manage::templates::test_email,
        // organizations
        manage::orgs::list_orgs,
        manage::orgs::read_org,
        manage::orgs::change_org,
        manage::orgs::delete_org,
    ]
}
