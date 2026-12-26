//! Sending one parcel through whichever provider is in use.

use kernel::post::Refusal;
use lettre::AsyncTransport;
use serde_json::json;

use super::{
    config::{Provider, Way},
    parcel::{Parcel, Taken},
    smtp::{server, why, write},
};

impl Provider {
    /// Sends a parcel. Without a usable provider this succeeds with `sent: false`.
    ///
    /// An error says why, and whether another try may help: a refused address stays refused, a mail
    /// server that did not answer may answer later.
    pub async fn deliver(&self, parcel: &Parcel) -> std::result::Result<Taken, Refusal> {
        if !self.ready() {
            return Ok(Taken {
                id: None,
                said: json!({"suppressed": true}),
                sent: false,
            });
        }
        let sender = parcel.from.clone().unwrap_or_else(|| self.sender.clone());
        let reply_to = parcel.reply_to.clone().or_else(|| self.reply_to.clone());
        match &self.way {
            Way::None => Ok(Taken {
                id: None,
                said: json!({"suppressed": true}),
                sent: false,
            }),
            Way::Sendly(sendly) => sendly.send(parcel, &sender, reply_to.as_deref()).await,
            Way::Smtp(server) => {
                let (message, id) =
                    write(parcel, &sender, reply_to.as_deref()).map_err(|e| (e, false))?;
                let answer = server.send(message).await.map_err(|e| {
                    (
                        format!("The mail server did not take it: {}", why(&e)),
                        !e.is_permanent(),
                    )
                })?;
                Ok(Taken {
                    id: Some(id),
                    said: json!({
                        "provider": "smtp",
                        "code": answer.code().to_string(),
                        "said": answer
                            .message()
                            .collect::<Vec<_>>()
                            .join(" ")
                            .chars()
                            .take(300)
                            .collect::<String>(),
                    }),
                    sent: true,
                })
            }
        }
    }
}
