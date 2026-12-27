//! The parts of Spin a function gets. Spin has more, such as key-value stores; what is not here, a
//! function cannot reach.

use anyhow::Result;
use spin_factor_otel::OtelFactor;
use spin_factor_outbound_http::OutboundHttpFactor;
use spin_factor_outbound_networking::{
    OutboundNetworkingFactor, runtime_config::RuntimeConfig as Networking,
};
use spin_factor_variables::VariablesFactor;
use spin_factor_wasi::{DummyFilesMounter, WasiFactor};
use spin_factors::RuntimeFactors;

use crate::functions::sandbox::Limits;

#[derive(RuntimeFactors)]
pub struct Factors {
    pub otel: OtelFactor,
    pub wasi: WasiFactor,
    pub variables: VariablesFactor,
    pub outbound_networking: OutboundNetworkingFactor,
    pub outbound_http: OutboundHttpFactor,
}

impl Factors {
    pub fn new() -> Result<Self> {
        Ok(Self {
            otel: OtelFactor::new("4.4.0", false)?,
            // No files at all: a function has nothing of this machine's disk.
            wasi: WasiFactor::new(DummyFilesMounter),
            variables: VariablesFactor::default(),
            outbound_networking: OutboundNetworkingFactor::new(),
            outbound_http: OutboundHttpFactor::default(),
        })
    }
}

/// Where functions may connect to: the internet, but not this machine or the network it is in.
///
/// Without this a function could read the metadata service of a cloud provider, or the database.
pub fn networking(limits: &Limits) -> Result<Networking> {
    // Addresses that stand for an IPv4 one (NAT64, 6to4) count as public, whatever is behind them,
    // so they are refused by their range.
    let blocked = if limits.private_network {
        vec![]
    } else {
        vec!["64:ff9b::/96".parse()?, "2002::/16".parse()?]
    };
    Ok(Networking {
        block_private_networks: !limits.private_network,
        blocked_ip_networks: blocked,
        ..Default::default()
    })
}
