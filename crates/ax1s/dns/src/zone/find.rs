//! Finds the answer in a zone: exact names, wildcards (RFC 4592), aliases, and names that were
//! handed to other servers.

use super::Zone;
use crate::{Answer, Data, Kind, Record, Soa, name};

/// How many aliases are followed inside the zone.
const MOST_ALIASES: usize = 16;

impl Zone {
    /// What this zone says about a name. A name outside of it is refused.
    ///
    /// Use it to answer from zones you keep somewhere else, for example one for each customer:
    ///
    /// ```no_run
    /// # async fn load(name: &str) -> ax1s_dns::Result<ax1s_dns::Zone> { Ok(ax1s_dns::Zone::new(name)) }
    /// use ax1s_dns::{Question, Server};
    ///
    /// let server = Server::new().answer(async |ask: Question| {
    ///     let zone = load(&ask.name).await?;
    ///     Ok(zone.answer(&ask.name, ask.kind))
    /// });
    /// ```
    pub fn answer(&self, name: &str, kind: Kind) -> Answer {
        if self.mistake.is_some() {
            return Answer::failed();
        }
        match name::clean(name) {
            Ok(name) if name::is_within(&name, &self.name) => self.find(name, kind),
            _ => Answer::refused(),
        }
    }

    /// The name must be clean, and in this zone.
    pub(crate) fn find(&self, mut name: String, kind: Kind) -> Answer {
        let mut found = Vec::new();
        for _ in 0..MOST_ALIASES {
            if let Some(cut) = self.handed_over(&name) {
                return if found.is_empty() {
                    self.referral(cut)
                } else {
                    Answer::ours(found)
                };
            }
            let Some(records) = self.records_of(&name) else {
                return Answer::no_such_name(found).soa(self.soa_record(true));
            };
            if name == self.name && kind == Kind::Soa {
                found.push(self.soa_record(false));
                return Answer::ours(found);
            }
            let wanted = match kind {
                // Only some of them, so nobody can use us to flood others (RFC 8482).
                Kind::ANY => records.first().map_or(kind, Record::kind),
                kind => kind,
            };
            let before = found.len();
            let renamed = |record: &Record| Record {
                name: name.clone(),
                ..record.clone()
            };
            found.extend(records.iter().filter(|r| r.kind() == wanted).map(renamed));
            if found.len() > before {
                return Answer::ours(found);
            }
            let alias = records.iter().find_map(|record| match &record.data {
                Data::Cname(target) => Some((target.clone(), renamed(record))),
                _ => None,
            });
            let Some((target, record)) = alias else {
                return Answer::ours(found).soa(self.soa_record(true));
            };
            found.push(record);
            if !name::is_within(&target, &self.name) {
                return Answer::ours(found);
            }
            name = target;
        }
        // The aliases go round in a circle.
        Answer::failed()
    }

    /// The records of a name, or those of the wildcard that stands for it.
    fn records_of(&self, name: &str) -> Option<&[Record]> {
        if let Some(records) = self.names.get(name) {
            return Some(records);
        }
        // Only the wildcard right below the closest name that exists counts.
        let closest = name::upwards(name)
            .skip(1)
            .find(|above| self.names.contains_key(*above))?;
        let wildcard = if closest == "." {
            "*".to_owned()
        } else {
            format!("*.{closest}")
        };
        self.names.get(&wildcard).map(Vec::as_slice)
    }

    /// The highest name, at or above this one, that belongs to other servers.
    fn handed_over(&self, name: &str) -> Option<&[Record]> {
        name::upwards(name)
            .take_while(|above| *above != self.name)
            .filter_map(|above| self.names.get(above))
            .filter(|records| records.iter().any(|record| record.kind() == Kind::Ns))
            .last()
            .map(Vec::as_slice)
    }

    /// "Ask those", with their addresses when they are in this zone.
    fn referral(&self, cut: &[Record]) -> Answer {
        let servers: Vec<Record> = cut
            .iter()
            .filter(|record| record.kind() == Kind::Ns)
            .cloned()
            .collect();
        let addresses = servers
            .iter()
            .filter_map(|record| match &record.data {
                Data::Ns(server) => self.names.get(server),
                _ => None,
            })
            .flatten()
            .filter(|record| matches!(record.kind(), Kind::A | Kind::Aaaa))
            .cloned()
            .collect();
        Answer::referral(servers, addresses)
    }

    /// The SOA record, as an answer or to say how long "nothing here" holds.
    fn soa_record(&self, for_nothing: bool) -> Record {
        let soa = self.soa.clone().unwrap_or_else(|| self.usual_soa());
        let ttl = if for_nothing {
            self.ttl.min(soa.negative_ttl)
        } else {
            self.ttl
        };
        Record {
            name: self.name.clone(),
            ttl,
            data: Data::Soa(soa),
        }
    }

    fn usual_soa(&self) -> Soa {
        let first =
            self.names
                .get(&self.name)
                .into_iter()
                .flatten()
                .find_map(|record| match &record.data {
                    Data::Ns(server) => Some(server.clone()),
                    _ => None,
                });
        let mailbox = format!("hostmaster.{}", self.name);
        // A zone with a very long name has no room for the word in front.
        let mailbox = name::clean(&mailbox).unwrap_or_else(|_| self.name.clone());
        Soa::new(first.unwrap_or_else(|| self.name.clone()), &mailbox)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn zone() -> Zone {
        Zone::new("Example.com.")
            .a("@", [1, 1, 1, 1])
            .a("*", [2, 2, 2, 2])
            .a("host.deep", [3, 3, 3, 3])
            .txt("*.wild", "w")
            .cname("alias", "www.example.com")
            .cname("www", "Example.com")
            .cname("out", "elsewhere.net")
            .cname("dead", "gone.wild.deep.example.com")
            .cname("loop1", "loop2.example.com")
            .cname("loop2", "loop1.example.com")
            .ns("sub", "ns.sub.example.com")
            .a("ns.sub", [4, 4, 4, 4])
            .check()
            .unwrap()
    }

    fn texts(answer: &Answer) -> Vec<String> {
        let line = |r: &Record| format!("{} {} {}", r.name, r.kind(), r.data);
        answer.records().iter().map(line).collect()
    }

    #[test]
    fn exact_names_come_before_wildcards() {
        let ask = |name: &str, kind| texts(&zone().answer(name, kind));
        assert_eq!(ask("example.com", Kind::A), ["example.com A 1.1.1.1"]);
        assert_eq!(ask("x.example.com", Kind::A), ["x.example.com A 2.2.2.2"]);
        assert_eq!(
            ask("y.X.example.com", Kind::A),
            ["y.x.example.com A 2.2.2.2"]
        );
        assert_eq!(
            ask("a.wild.example.com", Kind::Txt),
            ["a.wild.example.com TXT \"w\""]
        );
        // `deep` exists because `host.deep` does, so the wildcard says nothing about it or below.
        assert!(ask("deep.example.com", Kind::A).is_empty());
        assert!(!zone().answer("deep.example.com", Kind::A).is_no_such_name());
        assert!(
            zone()
                .answer("other.deep.example.com", Kind::A)
                .is_no_such_name()
        );
        // The wildcard has the name, but no such record.
        assert!(!zone().answer("x.example.com", Kind::Mx).is_no_such_name());
        assert!(zone().answer("example.org", Kind::A).is_refused());
        assert!(zone().answer("badexample.com", Kind::A).is_refused());
    }

    #[test]
    fn aliases_are_followed_inside_the_zone() {
        let ask = |name: &str, kind| texts(&zone().answer(name, kind));
        assert_eq!(
            ask("alias.example.com", Kind::A),
            [
                "alias.example.com CNAME www.example.com",
                "www.example.com CNAME example.com",
                "example.com A 1.1.1.1"
            ]
        );
        assert_eq!(
            ask("www.example.com", Kind::Cname),
            ["www.example.com CNAME example.com"]
        );
        assert_eq!(
            ask("out.example.com", Kind::A),
            ["out.example.com CNAME elsewhere.net"]
        );
        let dead = zone().answer("dead.example.com", Kind::A);
        assert!(dead.is_no_such_name() && dead.records().len() == 1);
        assert!(zone().answer("loop1.example.com", Kind::A).is_failed());
    }

    #[test]
    fn mistakes_are_told() {
        let zone = || Zone::new("example.com");
        for (zone, part) in [
            (Zone::new("a b"), "is not a DNS name"),
            (zone().a("a..b", [1, 1, 1, 1]), "is not a DNS name"),
            (zone().mx("@", 1, "mail server"), "is not a DNS name"),
            (zone().cname("@", "x.org"), "CNAME"),
            (zone().cname("a", "x.org").txt("a", "x"), "CNAME"),
            (zone().txt("a", "x").cname("a", "x.org"), "CNAME"),
            (
                zone().a("www.example.org.", [1, 1, 1, 1]),
                "not in the zone",
            ),
            (zone().caa("@", "", "x"), "CAA"),
            (zone().txt("@", "x".repeat(70_000)), "60,000"),
        ] {
            assert!(zone.answer("example.com", Kind::A).is_failed());
            let error = zone.check().unwrap_err();
            assert!(error.message().contains(part), "{error}");
        }
        let full = zone().a("www.example.com", [1, 1, 1, 1]).check().unwrap();
        assert_eq!(full.answer("www.example.com", Kind::A).records().len(), 1);
    }
}
