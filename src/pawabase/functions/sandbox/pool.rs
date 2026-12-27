//! Memory for the calls that run at once, set aside beforehand.
//!
//! Asking the system for memory at every call is slow when many run side by side. Instead there are
//! places made once, which a call uses and leaves clean for the next one.

use wasmtime::{Enabled, PoolingAllocationConfig};

use crate::functions::sandbox::Limits;

/// How much of each place is wiped by writing over it.
///
/// More than this is given back to the system, which makes every processor wait: with calls side by
/// side that took ten times as long as the calls. Linux from 6.7 says which pages a call changed,
/// so only those are written and stay in memory.
const KEPT: usize = 16 << 20;

/// Room for `limits.at_once` calls. Two more, for ones that are just ending.
///
/// A call is one component made of several modules, which is why there are more instances, tables
/// and memories than calls.
pub fn pool(limits: &Limits) -> PoolingAllocationConfig {
    let calls = limits.at_once as u32 + 2;
    let mut pool = PoolingAllocationConfig::default();
    pool.total_component_instances(calls)
        .total_core_instances(calls * 20)
        .total_memories(calls * 2)
        .total_tables(calls * 8)
        .total_stacks(calls * 2)
        .max_component_instance_size(10 << 20)
        .max_core_instance_size(10 << 20)
        .table_elements(100_000)
        .max_tables_per_module(4)
        .max_memory_size(limits.memory.next_multiple_of(64 << 10))
        .max_unused_warm_slots(calls)
        .linear_memory_keep_resident(KEPT)
        .table_keep_resident(1 << 20)
        .async_stack_keep_resident(64 << 10)
        .pagemap_scan(Enabled::Auto);
    pool
}
