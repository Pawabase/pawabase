//! Mail servers: connecting to one and writing a message for it.

use std::time::Duration;

use base64::Engine;
use lettre::{
    AsyncSmtpTransport, Message, Tokio1Executor,
    message::{Attachment, Mailbox, MultiPart, SinglePart, header::ContentType},
    transport::smtp::{
        authentication::Credentials,
        client::{Tls, TlsParameters},
    },
};

use super::parcel::Parcel;

/// A pooled, asynchronous SMTP connection.
pub type Server = AsyncSmtpTransport<Tokio1Executor>;

/// A connection to a mail server, from the settings as Studio writes them.
///
/// Port 465 speaks TLS from the first byte and 587 upgrades to it; both are the default for their
/// port and can be overridden. Once TLS is asked for it is required, never merely tried: a fallback
/// to plain text would hand the password to anyone in between.
pub fn server(
    host: &str,
    port: u16,
    ssl: Option<bool>,
    tls: Option<bool>,
    login: Option<(String, String)>,
) -> std::result::Result<Server, String> {
    let ssl = ssl.unwrap_or(port == 465);
    let secure =
        || TlsParameters::new(host.to_owned()).map_err(|_| format!("{host} is not a host's name."));
    let tls = if ssl {
        Tls::Wrapper(secure()?)
    } else if tls.unwrap_or(port == 587) {
        Tls::Required(secure()?)
    } else {
        Tls::None
    };
    let mut made = Server::builder_dangerous(host)
        .port(port)
        .tls(tls)
        .timeout(Some(Duration::from_secs(20)));
    if let Some((name, password)) = login {
        made = made.credentials(Credentials::new(name, password));
    }
    Ok(made.build())
}

/// A mail server's own words together with the causes underneath, since the outermost error is
/// often just "connection error".
pub fn why(error: &lettre::transport::smtp::Error) -> String {
    let mut said = error.to_string();
    let mut under = std::error::Error::source(error);
    while let Some(e) = under {
        let more = e.to_string();
        if !said.contains(&more) {
            said += &format!(": {more}");
        }
        under = e.source();
    }
    said
}

/// A parcel as a MIME message, and the `Message-ID` it carries. Line breaks in the subject are
/// removed: they would let a caller add headers of their own.
pub fn write(
    parcel: &Parcel,
    sender: &str,
    reply_to: Option<&str>,
) -> std::result::Result<(Message, String), String> {
    let mailbox = |address: &str| {
        address
            .trim()
            .parse::<Mailbox>()
            .map_err(|_| format!("\"{address}\" is not an email address."))
    };
    let sender = mailbox(sender).map_err(|_| {
        "There is no address to send from. Set the sender in Mail, under Delivery.".to_owned()
    })?;
    let id = format!("<{}@{}>", parcel.id, sender.email.domain());
    let mut builder = Message::builder()
        .from(sender)
        .message_id(Some(id.clone()))
        .subject(parcel.subject.replace(['\r', '\n'], " "));
    for to in &parcel.to {
        builder = builder.to(mailbox(to)?);
    }
    for to in &parcel.cc {
        builder = builder.cc(mailbox(to)?);
    }
    for to in &parcel.bcc {
        builder = builder.bcc(mailbox(to)?);
    }
    if let Some(to) = reply_to {
        builder = builder.reply_to(mailbox(to)?);
    }
    let (text, html) = (
        parcel.text.clone().unwrap_or_default(),
        parcel.html.clone().filter(|h| !h.is_empty()),
    );
    let failed = |_| "The mail could not be put together.".to_owned();
    let made = if parcel.attachments.is_empty() {
        match html {
            Some(html) => builder.multipart(MultiPart::alternative_plain_html(text, html)),
            None => builder.singlepart(SinglePart::plain(text)),
        }
    } else {
        let mut parts = match html {
            Some(html) => {
                MultiPart::mixed().multipart(MultiPart::alternative_plain_html(text, html))
            }
            None => MultiPart::mixed().singlepart(SinglePart::plain(text)),
        };
        for file in &parcel.attachments {
            let bytes = base64::engine::general_purpose::STANDARD
                .decode(&file.content)
                .map_err(|_| format!("The attachment \"{}\" is damaged.", file.filename))?;
            parts = parts.singlepart(Attachment::new(file.filename.clone()).body(
                bytes,
                ContentType::parse(&file.content_type).unwrap_or_else(|_| {
                    ContentType::parse("application/octet-stream").expect("a type")
                }),
            ));
        }
        builder.multipart(parts)
    };
    Ok((made.map_err(failed)?, id))
}
