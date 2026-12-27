//! Signature Version 4: what was asked, by whom and when, so that nobody can change it.

use super::keys::Credentials;
use crate::{
    file::{hex, sha256},
    links::encode,
};
use chrono::{DateTime, Utc};
use ring::hmac;

/// What is signed.
pub(super) struct Asked<'a> {
    pub method: &'a str,
    /// As it is sent, with its `%20`.
    pub path: &'a str,
    pub query: Vec<(String, String)>,
    /// Small letters. With `host`.
    pub headers: Vec<(String, String)>,
    pub region: &'a str,
}

const ALGORITHM: &str = "AWS4-HMAC-SHA256";

pub(super) fn time(now: DateTime<Utc>) -> String {
    now.format("%Y%m%dT%H%M%SZ").to_string()
}

/// `a=1&b=2`, in the order that is signed.
pub(super) fn query(pairs: &[(String, String)]) -> String {
    let mut pairs: Vec<_> = pairs.iter().map(|(n, v)| (encode(n), encode(v))).collect();
    pairs.sort_unstable();
    pairs.iter().map(|(name, value)| format!("{name}={value}")).collect::<Vec<_>>().join("&")
}

impl Asked<'_> {
    fn scope(&self, now: DateTime<Utc>) -> String {
        format!("{}/{}/s3/aws4_request", now.format("%Y%m%d"), self.region)
    }

    fn signed_headers(&mut self) -> String {
        self.headers.sort_unstable();
        self.headers.iter().map(|(name, _)| name.as_str()).collect::<Vec<_>>().join(";")
    }

    fn signature(&mut self, now: DateTime<Utc>, body: &str, secret: &str) -> String {
        let names = self.signed_headers();
        let mut text = format!("{}\n{}\n{}\n", self.method, self.path, query(&self.query));
        for (name, value) in &self.headers {
            let value: Vec<&str> = value.split_ascii_whitespace().collect();
            text.push_str(&format!("{name}:{}\n", value.join(" ")));
        }
        text.push_str(&format!("\n{names}\n{body}"));
        let sum = sha256(text.as_bytes());
        let text = format!("{ALGORITHM}\n{}\n{}\n{sum}", time(now), self.scope(now));

        let mut key = format!("AWS4{secret}").into_bytes();
        let day = now.format("%Y%m%d").to_string();
        for part in [&day, self.region, "s3", "aws4_request", &text] {
            let own = hmac::Key::new(hmac::HMAC_SHA256, &key);
            key = hmac::sign(&own, part.as_bytes()).as_ref().to_vec();
        }
        hex(&key)
    }

    /// Signs with headers. `body` is the SHA-256 of it.
    pub fn headers(mut self, now: DateTime<Utc>, body: &str, keys: &Credentials) -> Self {
        self.headers.push(("x-amz-date".into(), time(now)));
        self.headers.push(("x-amz-content-sha256".into(), body.into()));
        if let Some(session) = &keys.session {
            self.headers.push(("x-amz-security-token".into(), session.clone()));
        }
        let signature = self.signature(now, body, &keys.secret);
        let (scope, names) = (self.scope(now), self.signed_headers());
        let text = format!(
            "{ALGORITHM} Credential={}/{scope},SignedHeaders={names},Signature={signature}",
            keys.id
        );
        self.headers.push(("authorization".into(), text));
        self
    }

    /// Signs in the address, which then works for so many seconds. Gives what stands after the
    /// `?`.
    pub fn link(mut self, now: DateTime<Utc>, seconds: u64, keys: &Credentials) -> String {
        let names = self.signed_headers();
        for (name, value) in [
            ("X-Amz-Algorithm", ALGORITHM.into()),
            ("X-Amz-Credential", format!("{}/{}", keys.id, self.scope(now))),
            ("X-Amz-Date", time(now)),
            ("X-Amz-Expires", seconds.to_string()),
            ("X-Amz-SignedHeaders", names),
        ] {
            self.query.push((name.into(), value));
        }
        if let Some(session) = &keys.session {
            self.query.push(("X-Amz-Security-Token".into(), session.clone()));
        }
        let signature = self.signature(now, "UNSIGNED-PAYLOAD", &keys.secret);
        format!("{}&X-Amz-Signature={signature}", query(&self.query))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::TimeZone;

    const NOTHING: &str = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";

    fn keys() -> Credentials {
        Credentials::new("AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY")
    }

    fn asked<'a>(
        method: &'a str,
        path: &'a str,
        query: &[(&str, &str)],
        headers: &[(&str, &str)],
    ) -> Asked<'a> {
        let own = |pairs: &[(&str, &str)]| {
            pairs.iter().map(|(name, value)| ((*name).into(), (*value).into())).collect()
        };
        let mut headers: Vec<(String, String)> = own(headers);
        headers.push(("host".into(), "examplebucket.s3.amazonaws.com".into()));
        Asked { method, path, query: own(query), headers, region: "us-east-1" }
    }

    fn day() -> DateTime<Utc> {
        Utc.with_ymd_and_hms(2013, 5, 24, 0, 0, 0).unwrap()
    }

    /// The examples that AWS gives in "Signature Calculations for the Authorization Header".
    #[test]
    fn signs_as_aws_says() {
        let signed = |asked: Asked<'_>, body: &str| {
            let signed = asked.headers(day(), body, &keys());
            let (_, text) = signed.headers.last().unwrap().clone();
            text.rsplit_once("Signature=").unwrap().1.to_owned()
        };
        assert_eq!(
            signed(asked("GET", "/test.txt", &[], &[("range", "bytes=0-9")]), NOTHING),
            "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
        );
        let headers = [
            ("date", "Fri, 24 May 2013 00:00:00 GMT"),
            ("x-amz-storage-class", "REDUCED_REDUNDANCY"),
        ];
        assert_eq!(
            signed(
                asked("PUT", "/test%24file.text", &[], &headers),
                &sha256(b"Welcome to Amazon S3.")
            ),
            "98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd"
        );
        assert_eq!(
            signed(asked("GET", "/", &[("lifecycle", "")], &[]), NOTHING),
            "fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543"
        );
        assert_eq!(
            signed(asked("GET", "/", &[("max-keys", "2"), ("prefix", "J")], &[]), NOTHING),
            "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"
        );
    }

    /// The one in "Authenticating Requests: Using Query Parameters".
    #[test]
    fn signs_links_as_aws_says() {
        let link = asked("GET", "/test.txt", &[], &[]).link(day(), 86_400, &keys());
        assert!(
            link.ends_with("aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404"),
            "{link}"
        );
    }
}
