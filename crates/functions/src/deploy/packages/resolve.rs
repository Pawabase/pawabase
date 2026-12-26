//! Working out which version of everything a function gets, before anything is downloaded.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::sync::LazyLock;

use futures::StreamExt;
use kernel::Result;
use regex::Regex;

use super::Packages;
use crate::deploy::packages::AT_ONCE;
use crate::deploy::packages::registry::{About, Manifest};
use crate::deploy::semver::best;

/// The most packages one function may come to.
const MOST: usize = 200;

pub static NAME: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^(@[a-z0-9~-][a-z0-9._~-]*/)?[a-zA-Z0-9~_-][a-zA-Z0-9._~-]*$")
        .expect("a pattern of ours")
});

/// A package and its version.
type Id = (String, String);

/// What a name and a range came to.
#[derive(Default)]
pub struct Resolved {
    /// Every package that is needed, with what each needs in turn.
    pub chosen: BTreeMap<Id, (Manifest, Vec<(String, String)>)>,
    /// The version each request, a name and a range, means.
    pub settled: HashMap<(String, String), Id>,
    /// The same as it is written down: `{"name@range": "version"}`.
    pub used: BTreeMap<String, String>,
}
impl Packages {
    /// Follows `wanted` down to everything it needs. `lock` is what an earlier deploy settled on: it
    /// is kept to wherever npm still has it.
    pub(super) async fn resolve(
        &self,
        wanted: &BTreeMap<String, String>,
        lock: &BTreeMap<String, String>,
    ) -> Result<Resolved, String> {
        let mut about = HashMap::<String, About>::new();
        let Resolved {
            mut chosen,
            mut settled,
            mut used,
        } = Resolved::default();
        let mut open: Vec<(String, String)> =
            wanted.iter().map(|(n, r)| (n.clone(), r.clone())).collect();
        while !open.is_empty() {
            let mut names = HashSet::new();
            for (name, range) in &open {
                let (name, _) = real(name, range);
                if !NAME.is_match(name) {
                    return Err(format!("\"{name}\" is not the name of a package."));
                }
                if !about.contains_key(name) {
                    names.insert(name.to_owned());
                }
            }
            let questions: Vec<_> = names
                .into_iter()
                .map(|name| async move {
                    let found = self.about(&name).await;
                    (name, found)
                })
                .collect();
            let mut asked = futures::stream::iter(questions).buffer_unordered(AT_ONCE);
            while let Some((name, found)) = asked.next().await {
                about.insert(name, found?);
            }
            drop(asked);
            let mut more = Vec::new();
            for (name, range) in open.drain(..) {
                let (its, range_of_it) = real(&name, &range);
                let known = &about[its];
                let key = format!("{name}@{range}");
                let version = lock
                    .get(&key)
                    .filter(|v| known.versions.contains_key(*v))
                    .cloned()
                    .or_else(|| best(range_of_it, known.versions.keys(), &known.tags))
                    .filter(|v| known.versions.contains_key(v))
                    .ok_or_else(|| format!("There is no version {range_of_it} of {its} on npm."))?;
                used.insert(key, version.clone());
                let id = (its.to_owned(), version);
                settled.insert((name, range), id.clone());
                if chosen.contains_key(&id) {
                    continue;
                }
                if chosen.len() == MOST {
                    return Err(format!("It needs more than {MOST} packages."));
                }
                let manifest = known.versions[&id.1].clone();
                let mut needs: BTreeMap<String, String> = manifest
                    .peer_dependencies
                    .iter()
                    .filter(|(peer, _)| {
                        !manifest
                            .peer_dependencies_meta
                            .get(*peer)
                            .is_some_and(|m| m.optional)
                    })
                    .map(|(n, r)| (n.clone(), r.clone()))
                    .collect();
                needs.extend(manifest.dependencies.clone());
                needs.retain(|need, _| {
                    !manifest.optional_dependencies.contains_key(need) && *need != id.0
                }); // optional: mostly native code for one kind of machine
                let needs: Vec<_> = needs.into_iter().collect();
                more.extend(
                    needs
                        .iter()
                        .filter(|need| !settled.contains_key(*need))
                        .cloned(),
                );
                chosen.insert(id, (manifest, needs));
            }
            more.sort();
            more.dedup();
            open = more;
        }
        Ok(Resolved {
            chosen,
            settled,
            used,
        })
    }
}

/// `npm:other@^1` is another package under this name.
fn real<'a>(name: &'a str, range: &'a str) -> (&'a str, &'a str) {
    let Some(alias) = range.strip_prefix("npm:") else {
        return (name, range.trim());
    };
    match alias.rfind('@') {
        Some(at) if at > 0 => (&alias[..at], &alias[at + 1..]),
        _ => (alias, "latest"),
    }
}
