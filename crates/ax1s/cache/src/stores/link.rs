//! A connection to one Redis, or to a cluster of them.

use redis::{
    Client, Cmd, Pipeline, RedisFuture, RedisResult, Value,
    aio::{ConnectionLike, ConnectionManager, ConnectionManagerConfig},
    cluster::ClusterClientBuilder,
    cluster_async::ClusterConnection,
    cluster_routing::{Route, RoutingInfo, SingleNodeRoutingInfo, SlotAddr},
};
use std::{borrow::Cow, time::Duration};

/// A clone is another handle to the same connection.
#[derive(Clone)]
pub(crate) enum Link {
    One(ConnectionManager),
    Cluster(ClusterConnection),
}

/// The addresses of `redis-cluster://user:password@one:7000,two:7000`, or `None` when it is one
/// server. The name and password count for all of them.
fn cluster(url: &str) -> Option<Vec<String>> {
    let (scheme, hosts) = url.split_once("://")?;
    let scheme = scheme.strip_suffix("-cluster")?;
    let (login, hosts) = match hosts.rsplit_once('@') {
        Some((login, hosts)) => (format!("{login}@"), hosts),
        None => (String::new(), hosts),
    };
    Some(hosts.split(',').map(|host| format!("{scheme}://{login}{}", host.trim())).collect())
}

/// How long things may take.
pub(crate) struct Patience {
    pub connect: Duration,
    pub answer: Duration,
    pub retries: usize,
}

impl Link {
    /// Connects.
    pub async fn open(url: &str, patience: Patience) -> RedisResult<Self> {
        let Some(nodes) = cluster(url) else {
            let client = Client::open(url)?;
            let config = ConnectionManagerConfig::new()
                .set_connection_timeout(Some(patience.connect))
                .set_response_timeout(Some(patience.answer))
                .set_number_of_retries(patience.retries);
            let connection = client.get_connection_manager_with_config(config).await?;
            return Ok(Self::One(connection));
        };
        let connection = ClusterClientBuilder::new(nodes)
            .connection_timeout(patience.connect)
            .response_timeout(patience.answer)
            .build()?
            .get_async_connection()
            .await?;
        Ok(Self::Cluster(connection))
    }
}

/// In a cluster every key gets this in front. The braces put all of them in one slot, so that
/// tags, and many keys in one call, work there too.
const SLOT: &str = "{ax1s-cache}";

/// The number of that slot: `CLUSTER KEYSLOT {ax1s-cache}`.
const NUMBER: u16 = 9218;

impl Link {
    /// The key as Redis knows it.
    pub fn key<'a>(&self, key: &'a str) -> Cow<'a, str> {
        match self {
            Self::One(_) => Cow::Borrowed(key),
            Self::Cluster(_) => Cow::Owned(format!("{SLOT}{key}")),
        }
    }

    /// One step of a scan. In a cluster, on the server that has the keys.
    pub async fn scan(&mut self, command: Cmd) -> RedisResult<(u64, Vec<Vec<u8>>)> {
        match self {
            Self::One(connection) => command.query_async(connection).await,
            Self::Cluster(connection) => {
                let server =
                    SingleNodeRoutingInfo::SpecificNode(Route::new(NUMBER, SlotAddr::Master));
                let answer =
                    connection.route_command(command, RoutingInfo::SingleNode(server)).await?;
                Ok(redis::from_redis_value(answer)?)
            }
        }
    }
}

impl ConnectionLike for Link {
    fn req_packed_command<'a>(&'a mut self, cmd: &'a Cmd) -> RedisFuture<'a, Value> {
        match self {
            Self::One(connection) => connection.req_packed_command(cmd),
            Self::Cluster(connection) => connection.req_packed_command(cmd),
        }
    }

    fn req_packed_commands<'a>(
        &'a mut self,
        cmd: &'a Pipeline,
        offset: usize,
        count: usize,
    ) -> RedisFuture<'a, Vec<Value>> {
        match self {
            Self::One(connection) => connection.req_packed_commands(cmd, offset, count),
            Self::Cluster(connection) => connection.req_packed_commands(cmd, offset, count),
        }
    }

    fn get_db(&self) -> i64 {
        match self {
            Self::One(connection) => connection.get_db(),
            Self::Cluster(connection) => connection.get_db(),
        }
    }
}
