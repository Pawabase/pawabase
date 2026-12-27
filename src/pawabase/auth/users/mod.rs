//! People: reading, making and showing them.

mod current;
mod fields;
mod store;
mod user;

pub use fields::{avatar, email, made_up_username, metadata, name, new_id, username};
pub use store::{New, claim, create, full_account, has_way_in, roles_exist, set_roles, taken};
pub use user::{SELECT, User};
