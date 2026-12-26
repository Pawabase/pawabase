//! AWS Signature Version 4, for S3 and what speaks like it.
//!
//! Written here, not taken from Amazon's SDK, because it is all we need of it. The tests hold it
//! to the examples Amazon publishes.

use chrono::{DateTime, Utc};
use hmac::{Hmac, Mac};
use sha2::{Digest, Sha256};

/// The sha256 of nothing, for requests without a body.
pub const EMPTY_BODY_SHA256: &str =
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";

/// Who signs, and for which region.
pub struct Keys {
    pub access: String,
    pub secret: String,
    pub region: String,
}

/// The request to sign. `path` is encoded already; `query` and `headers` (small letters) are as
/// they are, in any order.
pub struct CanonicalRequest<'a> {
    pub method: &'a str,
    pub host: &'a str,
    pub path: &'a str,
    pub query: Vec<(String, String)>,
    pub headers: Vec<(String, String)>,
}

/// One step of the chain the signing key is made by.
fn hmac_sha256(key: &[u8], text: &str) -> Vec<u8> {
    let mut mac = Hmac::<Sha256>::new_from_slice(key).expect("any length is a key");
    mac.update(text.as_bytes());
    mac.finalize().into_bytes().to_vec()
}

/// Everything but unreserved characters, the slash too.
fn encode_strict(text: &str) -> String {
    crate::objects::names::encode_path(text).replace('/', "%2F")
}

/// The query as it is signed: encoded, and sorted by name.
fn canonical_query(pairs: &[(String, String)]) -> String {
    let mut pairs: Vec<(String, String)> = pairs
        .iter()
        .map(|(k, v)| (encode_strict(k), encode_strict(v)))
        .collect();
    pairs.sort();
    pairs
        .iter()
        .map(|(k, v)| format!("{k}={v}"))
        .collect::<Vec<_>>()
        .join("&")
}

impl Keys {
    /// What a signature is valid for: a day, a region and the service.
    fn scope(&self, at: DateTime<Utc>) -> String {
        format!("{}/{}/s3/aws4_request", at.format("%Y%m%d"), self.region)
    }

    /// Signs a request that was put in its canonical form.
    pub(crate) fn signature(&self, at: DateTime<Utc>, canonical: &str) -> String {
        let text = format!(
            "AWS4-HMAC-SHA256\n{}\n{}\n{}",
            at.format("%Y%m%dT%H%M%SZ"),
            self.scope(at),
            hex::encode(Sha256::digest(canonical))
        );
        let day = hmac_sha256(
            format!("AWS4{}", self.secret).as_bytes(),
            &at.format("%Y%m%d").to_string(),
        );
        hex::encode(hmac_sha256(
            &hmac_sha256(
                &hmac_sha256(&hmac_sha256(&day, &self.region), "s3"),
                "aws4_request",
            ),
            &text,
        ))
    }

    /// The request as Amazon wants it signed, and the names of the headers in it.
    fn canonical(
        asked: &CanonicalRequest,
        headers: &mut Vec<(String, String)>,
        body: &str,
    ) -> (String, String) {
        headers.push(("host".into(), asked.host.into()));
        headers.sort();
        let names = headers
            .iter()
            .map(|(k, _)| k.as_str())
            .collect::<Vec<_>>()
            .join(";");
        let lines: String = headers
            .iter()
            .map(|(k, v)| format!("{k}:{}\n", v.trim()))
            .collect();
        (
            format!(
                "{}\n{}\n{}\n{lines}\n{names}\n{body}",
                asked.method,
                asked.path,
                canonical_query(&asked.query)
            ),
            names,
        )
    }

    /// The headers to send with a request, whose body has this sha256.
    pub fn sign(
        &self,
        asked: &CanonicalRequest,
        body: &str,
        at: DateTime<Utc>,
    ) -> Vec<(String, String)> {
        let mut headers = asked.headers.clone();
        headers.extend([
            ("x-amz-content-sha256".into(), body.into()),
            ("x-amz-date".into(), at.format("%Y%m%dT%H%M%SZ").to_string()),
        ]);
        let (canonical, names) = Self::canonical(asked, &mut headers, body);
        headers.retain(|(k, _)| k != "host");
        headers.push((
            "authorization".into(),
            format!(
                "AWS4-HMAC-SHA256 Credential={}/{},SignedHeaders={names},Signature={}",
                self.access,
                self.scope(at),
                self.signature(at, &canonical)
            ),
        ));
        headers
    }

    /// The query of an address anyone can use for `seconds`. The headers asked for must be sent
    /// as they are here.
    pub fn presign(&self, mut asked: CanonicalRequest, seconds: u64, at: DateTime<Utc>) -> String {
        let mut headers = asked.headers.clone();
        let mut names: Vec<&str> = headers
            .iter()
            .map(|(k, _)| k.as_str())
            .chain(["host"])
            .collect();
        names.sort_unstable();
        asked.query.extend(
            [
                ("X-Amz-Algorithm", "AWS4-HMAC-SHA256".to_owned()),
                (
                    "X-Amz-Credential",
                    format!("{}/{}", self.access, self.scope(at)),
                ),
                ("X-Amz-Date", at.format("%Y%m%dT%H%M%SZ").to_string()),
                ("X-Amz-Expires", seconds.to_string()),
                ("X-Amz-SignedHeaders", names.join(";")),
            ]
            .map(|(k, v)| (k.to_owned(), v)),
        );
        let (canonical, _) = Self::canonical(&asked, &mut headers, "UNSIGNED-PAYLOAD");
        format!(
            "{}&X-Amz-Signature={}",
            canonical_query(&asked.query),
            self.signature(at, &canonical)
        )
    }
}

/// The examples in Amazon's own description of the signature.
#[cfg(test)]
mod tests {
    use super::*;
    use chrono::TimeZone;
    fn keys() -> Keys {
        Keys {
            access: "AKIAIOSFODNN7EXAMPLE".into(),
            secret: "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY".into(),
            region: "us-east-1".into(),
        }
    }
    fn asked<'a>(
        method: &'a str,
        path: &'a str,
        query: &[(&str, &str)],
        headers: &[(&str, &str)],
    ) -> CanonicalRequest<'a> {
        let own = |l: &[(&str, &str)]| {
            l.iter()
                .map(|(k, v)| (k.to_string(), v.to_string()))
                .collect()
        };
        CanonicalRequest {
            method,
            host: "examplebucket.s3.amazonaws.com",
            path,
            query: own(query),
            headers: own(headers),
        }
    }
    #[test]
    fn as_amazon_signs() {
        let at = Utc.with_ymd_and_hms(2013, 5, 24, 0, 0, 0).unwrap();
        let signature = |asked: CanonicalRequest, body: &str| {
            keys()
                .sign(&asked, body, at)
                .pop()
                .unwrap()
                .1
                .rsplit_once('=')
                .unwrap()
                .1
                .to_owned()
        };
        assert_eq!(
            signature(
                asked("GET", "/test.txt", &[], &[("range", "bytes=0-9")]),
                EMPTY_BODY_SHA256
            ),
            "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
        );
        assert_eq!(
            signature(
                asked(
                    "PUT",
                    "/test%24file.text",
                    &[],
                    &[
                        ("date", "Fri, 24 May 2013 00:00:00 GMT"),
                        ("x-amz-storage-class", "REDUCED_REDUNDANCY")
                    ]
                ),
                &hex::encode(Sha256::digest("Welcome to Amazon S3."))
            ),
            "98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd"
        );
        assert_eq!(
            signature(
                asked("GET", "/", &[("prefix", "J"), ("max-keys", "2")], &[]),
                EMPTY_BODY_SHA256
            ),
            "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"
        );
        assert!(keys().presign(asked("GET", "/test.txt", &[], &[]), 86400, at).ends_with("X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404"));
    }
}
