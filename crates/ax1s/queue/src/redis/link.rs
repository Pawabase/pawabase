//! A connection to one Redis, or to a cluster of them.

use redis::{
    Client, Cmd, Pipeline, RedisFuture, RedisResult, Value,
    aio::{ConnectionLike, ConnectionManager, ConnectionManagerConfig},
    cluster::ClusterClientBuilder,
    cluster_async::ClusterConnection,
};
use std::time::Duration;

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
    /// Connects. The client is one of the servers, for what needs a connection of its own.
    pub async fn open(url: &str, patience: Patience) -> RedisResult<(Client, Self)> {
        let Some(nodes) = cluster(url) else {
            let client = Client::open(url)?;
            let config = ConnectionManagerConfig::new()
                .set_connection_timeout(Some(patience.connect))
                .set_response_timeout(Some(patience.answer))
                .set_number_of_retries(patience.retries);
            let connection = client.get_connection_manager_with_config(config).await?;
            return Ok((client, Self::One(connection)));
        };
        let client = Client::open(nodes[0].as_str())?;
        let connection = ClusterClientBuilder::new(nodes)
            .connection_timeout(patience.connect)
            .response_timeout(patience.answer)
            .build()?
            .get_async_connection()
            .await?;
        Ok((client, Self::Cluster(connection)))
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
