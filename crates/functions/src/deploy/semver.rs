//! npm's version ranges: which version of a package `^1.2.0` or `>=2 <4 || 5.x` means.

use std::cmp::Ordering;
use std::collections::HashMap;

/// A part of what comes after the dash. What is not a prerelease comes after all of them, and `First` before.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Pre {
    First,
    Number(u64),
    Word(String),
    Released,
}
/// A version: three numbers, and what comes after the dash.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Version {
    pub numbers: [u64; 3],
    pub pre: Vec<Pre>,
}
/// How a version compares to a bound.
#[derive(Clone, Copy, Debug)]
enum Op {
    Less,
    LessOrSame,
    Same,
    MoreOrSame,
    More,
}
/// One end of a range.
type Bound = (Op, Version);

/// Reads what comes after the dash.
fn pre(text: Option<&str>) -> Vec<Pre> {
    text.map_or_else(
        || vec![Pre::Released],
        |t| {
            t.split('.')
                .map(|p| p.parse().map_or_else(|_| Pre::Word(p.into()), Pre::Number))
                .collect()
        },
    )
}
/// Below every version with these numbers, its prereleases too.
fn below(numbers: [u64; 3]) -> Version {
    Version {
        numbers,
        pre: vec![Pre::First],
    }
}
/// `1.2`, `v1.x`, `1.2.3-beta.1+build`: what is not written, or a star, is nothing.
fn partial(text: &str) -> Option<([Option<u64>; 3], Option<&str>)> {
    let text = text.trim_start_matches('v').split('+').next()?;
    let (numbers, pre) = match text.split_once('-') {
        Some((n, p)) if !p.is_empty() => (n, Some(p)),
        Some(_) => return None,
        None => (text, None),
    };
    let mut out = [None; 3];
    if numbers.is_empty() {
        return Some((out, pre));
    }
    for (i, part) in numbers.split('.').enumerate() {
        *out.get_mut(i)? = if matches!(part, "x" | "X" | "*") {
            None
        } else {
            Some(part.parse().ok()?)
        };
    }
    Some((out, pre))
}

/// Reads a whole version.
pub fn parse(text: &str) -> Option<Version> {
    let ([Some(a), Some(b), Some(c)], after) = partial(text.trim())? else {
        return None;
    };
    Some(Version {
        numbers: [a, b, c],
        pre: pre(after),
    })
}

/// One comparator (`^1.2`) as plain ones (`>= 1.2.0`, `< 2.0.0`).
fn bounds(text: &str) -> Option<Vec<Bound>> {
    let at = text
        .find(|c: char| !matches!(c, '^' | '~' | '>' | '<' | '='))
        .unwrap_or(text.len());
    let (op, rest) = text.split_at(at);
    let ([major, minor, patch], after) = partial(rest)?;
    let Some(major) = major else {
        return Some(if matches!(op, "<" | ">") {
            vec![(Op::Less, below([0; 3]))]
        } else {
            vec![]
        });
    };
    let patch = minor.and(patch);
    let low = Version {
        numbers: [major, minor.unwrap_or(0), patch.unwrap_or(0)],
        pre: pre(after),
    };
    // past everything a shortened version stands for
    let past = match minor {
        None => below([major + 1, 0, 0]),
        Some(minor) => below([major, minor + 1, 0]),
    };
    let whole = patch.is_some();
    Some(match op {
        "^" => {
            let past = match (major, minor, patch) {
                (1.., ..) | (_, None, _) => below([major + 1, 0, 0]),
                (_, Some(m @ 1..), _) | (_, Some(m), None) => below([0, m + 1, 0]),
                (_, _, Some(p)) => below([0, 0, p + 1]),
            };
            vec![(Op::MoreOrSame, low), (Op::Less, past)]
        }
        "~" | "~>" => vec![(Op::MoreOrSame, low), (Op::Less, past)],
        ">" if whole => vec![(Op::More, low)],
        ">" => vec![(Op::MoreOrSame, past)],
        ">=" => vec![(Op::MoreOrSame, low)],
        "<" if whole => vec![(Op::Less, low)],
        "<" => vec![(Op::Less, below(low.numbers))],
        "<=" if whole => vec![(Op::LessOrSame, low)],
        "<=" => vec![(Op::Less, past)],
        "" | "=" if whole => vec![(Op::Same, low)],
        "" | "=" => vec![(Op::MoreOrSame, low), (Op::Less, past)],
        _ => return None,
    })
}

/// Reads a range: any of these sets, and all bounds within one.
fn sets(wanted: &str) -> Option<Vec<Vec<Bound>>> {
    wanted
        .split("||")
        .map(|one| {
            let words: Vec<&str> = one.split_whitespace().collect();
            if let [low, "-", high] = words[..] {
                return Some(
                    [bounds(&format!(">={low}"))?, bounds(&format!("<={high}"))?].concat(),
                );
            }
            // an operator may stand apart from its version: ">= 1.2"
            let mut joined: Vec<String> = Vec::new();
            for word in words {
                match joined.last_mut() {
                    Some(last) if last.chars().all(|c| "^~<>=".contains(c)) => last.push_str(word),
                    _ => joined.push(word.into()),
                }
            }
            Some(
                joined
                    .iter()
                    .map(|word| bounds(word))
                    .collect::<Option<Vec<_>>>()?
                    .concat(),
            )
        })
        .collect()
}

/// Whether a version is within every bound of a set.
fn fits(version: &Version, set: &[Bound]) -> bool {
    let within = set.iter().all(|(op, bound)| {
        let order = version.cmp(bound);
        match op {
            Op::Less => order == Ordering::Less,
            Op::LessOrSame => order != Ordering::Greater,
            Op::Same => order == Ordering::Equal,
            Op::MoreOrSame => order != Ordering::Less,
            Op::More => order == Ordering::Greater,
        }
    });
    // a prerelease is only meant by a range that names one of the same version
    within
        && (version.pre == [Pre::Released]
            || set.iter().any(|(_, bound)| {
                bound.numbers == version.numbers
                    && !matches!(bound.pre[0], Pre::Released | Pre::First)
            }))
}

/// The version `wanted` (a range, or a tag such as `latest`) means: the one tagged latest when it fits, otherwise the highest.
pub fn best<'a>(
    wanted: &str,
    versions: impl Iterator<Item = &'a String>,
    tags: &HashMap<String, String>,
) -> Option<String> {
    if let Some(version) = tags.get(wanted) {
        return Some(version.clone());
    }
    let sets = sets(wanted)?;
    let fitting: Vec<(Version, &String)> = versions
        .filter_map(|text| Some((parse(text)?, text)))
        .filter(|(version, _)| sets.iter().any(|set| fits(version, set)))
        .collect();
    if let Some(latest) = tags
        .get("latest")
        .filter(|latest| fitting.iter().any(|(_, text)| text == latest))
    {
        return Some(latest.clone());
    }
    fitting.into_iter().max().map(|(_, text)| text.clone())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ranges_mean_what_npm_says() {
        let versions: Vec<String> = [
            "0.0.3",
            "0.2.3",
            "0.2.9",
            "0.3.0",
            "1.0.0",
            "1.2.3",
            "1.2.9",
            "1.9.0",
            "2.0.0-beta.1",
            "2.0.0-beta.10",
            "2.0.0",
            "2.1.0",
            "3.0.0-rc.1",
        ]
        .map(String::from)
        .into();
        let find = |wanted: &str| {
            best(
                wanted,
                versions.iter(),
                &HashMap::from([("next".to_owned(), "3.0.0-rc.1".to_owned())]),
            )
            .unwrap_or_default()
        };
        for (wanted, version) in [
            ("^1.2.0", "1.9.0"),
            ("~1.2.3", "1.2.9"),
            ("^0.2.3", "0.2.9"),
            ("^0.0.3", "0.0.3"),
            ("1.x", "1.9.0"),
            ("1.2", "1.2.9"),
            ("*", "2.1.0"),
            ("", "2.1.0"),
            (">=1.0.0 <2.0.0", "1.9.0"),
            (">= 1.0 < 2", "1.9.0"),
            ("<1 || >=2.1", "2.1.0"),
            ("1.0.0 - 1.2.3", "1.2.3"),
            ("1.0.0 - 1.2", "1.2.9"),
            ("=1.2.3", "1.2.3"),
            ("v1.2.3", "1.2.3"),
            ("^2.0.0-beta.1 <2.0.0", "2.0.0-beta.10"),
            (">2.1.0", ""),
            ("next", "3.0.0-rc.1"),
            ("^4", ""),
            ("nonsense", ""),
            ("<=1.2", "1.2.9"),
            (">1.2", "2.1.0"),
        ] {
            assert_eq!(find(wanted), version, "{wanted}");
        }
    }
}
