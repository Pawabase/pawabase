//! What S3 says, and what we say to it, in its own words.

use quick_xml::{de::from_str, escape::escape};
use serde::{Deserialize, de::DeserializeOwned};

/// Reads an answer. Nothing, when it is another one.
pub(super) fn read<T: DeserializeOwned>(text: &str) -> Option<T> {
    from_str(text).ok()
}

#[derive(Debug, Default, Deserialize)]
#[serde(rename = "Error")]
pub(super) struct Refusal {
    #[serde(rename = "Code")]
    pub code: String,
    #[serde(rename = "Message", default)]
    pub message: String,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "PascalCase")]
pub(super) struct Listed {
    #[serde(default)]
    pub contents: Vec<Content>,
    #[serde(default)]
    pub common_prefixes: Vec<Common>,
    pub next_continuation_token: Option<String>,
    #[serde(default)]
    pub is_truncated: bool,
    pub encoding_type: Option<String>,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "PascalCase")]
pub(super) struct Content {
    pub key: String,
    pub size: u64,
    #[serde(rename = "ETag", default)]
    pub etag: String,
    pub last_modified: Option<String>,
}

#[derive(Debug, Deserialize)]
pub(super) struct Common {
    #[serde(rename = "Prefix")]
    pub prefix: String,
}

#[derive(Debug, Deserialize)]
pub(super) struct Started {
    #[serde(rename = "UploadId")]
    pub id: String,
}

#[derive(Debug, Deserialize)]
pub(super) struct Done {
    #[serde(rename = "ETag")]
    pub etag: String,
}

#[derive(Debug, Deserialize)]
pub(super) struct Parts {
    #[serde(rename = "Part", default)]
    pub parts: Vec<OnePart>,
    #[serde(rename = "NextPartNumberMarker")]
    pub next: Option<String>,
    #[serde(rename = "IsTruncated", default)]
    pub more: bool,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "PascalCase")]
pub(super) struct OnePart {
    #[serde(rename = "PartNumber")]
    pub number: u32,
    pub size: u64,
    #[serde(rename = "ETag")]
    pub etag: String,
}

#[derive(Debug, Deserialize)]
pub(super) struct Uploads {
    #[serde(rename = "Upload", default)]
    pub uploads: Vec<OneUpload>,
    #[serde(rename = "NextKeyMarker")]
    pub next_name: Option<String>,
    #[serde(rename = "NextUploadIdMarker")]
    pub next_id: Option<String>,
    #[serde(rename = "IsTruncated", default)]
    pub more: bool,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "PascalCase")]
pub(super) struct OneUpload {
    pub key: String,
    #[serde(rename = "UploadId")]
    pub id: String,
    pub initiated: Option<String>,
}

/// What could not be removed.
#[derive(Debug, Deserialize)]
pub(super) struct Removed {
    #[serde(rename = "Error", default)]
    pub errors: Vec<Refusal>,
}

pub(super) fn remove(names: &[String]) -> String {
    let all = names.iter().map(|name| format!("<Object><Key>{}</Key></Object>", escape(name)));
    format!("<Delete><Quiet>true</Quiet>{}</Delete>", all.collect::<String>())
}

pub(super) fn finish(parts: &[crate::Part]) -> String {
    let all = parts.iter().map(|part| {
        let (number, etag) = (part.number, escape(&part.etag));
        format!("<Part><PartNumber>{number}</PartNumber><ETag>\"{etag}\"</ETag></Part>")
    });
    format!("<CompleteMultipartUpload>{}</CompleteMultipartUpload>", all.collect::<String>())
}
