//! What every store must do. Each case runs against each of them.

mod common;

#[path = "cases/store.rs"]
mod store;
#[path = "cases/worker.rs"]
mod worker;

macro_rules! on_every_store {
    ($($module:ident :: $case:ident)*) => {
        on_every_store!(@ memory "memory" $($module::$case)*);
        on_every_store!(@ redis "redis" $($module::$case)*);
        on_every_store!(@ postgres "postgres" $($module::$case)*);
        on_every_store!(@ mysql "mysql" $($module::$case)*);
        on_every_store!(@ sqlite "sqlite" $($module::$case)*);
    };
    (@ memory $feature:literal $($module:ident :: $case:ident)*) => {
        mod memory { $(on_every_store!(# memory $module $case);)* }
    };
    (@ $place:ident $feature:literal $($module:ident :: $case:ident)*) => {
        #[cfg(feature = $feature)]
        mod $place { $(on_every_store!(# $place $module $case);)* }
    };
    (# $place:ident $module:ident $case:ident) => {
        #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
        async fn $case() -> ax1s_queue::Result {
            let place = crate::common::$place().await;
            crate::$module::$case(&place).await?;
            place.clean().await
        }
    };
}

on_every_store! {
    store::urgent_first_then_oldest_and_delayed_later
    store::a_lease_that_ran_out_goes_to_another
    store::a_job_that_kills_its_worker_ends_among_the_failed
    store::a_unique_key_is_held_until_the_end
    store::only_known_names_and_queues_in_order
    store::failed_jobs_are_paged_replayed_and_forgotten
    store::cancel_find_and_clear
    store::odd_text_survives
    worker::many_workers_do_each_job_once
    worker::errors_panics_and_timeouts_try_again
    worker::giving_up_and_unreadable_jobs_fail_at_once
    worker::a_long_job_is_held
    worker::a_cancelled_job_is_stopped
    worker::stopping_waits_and_gives_back
    worker::an_idle_worker_wakes_at_once
    worker::a_burst_of_delayed_jobs_is_on_time
}

/// Cases that not every store can do.
macro_rules! on {
    ($($place:ident $feature:literal: $($module:ident :: $case:ident)*;)*) => {$(
        #[cfg(feature = $feature)]
        mod $place { $(on_every_store!(# $place $module $case);)* }
    )*};
}

mod shared {
    on! {
        redis "redis": worker::servers_share_the_jobs;
        postgres "postgres": store::within_a_transaction worker::servers_share_the_jobs;
        mysql "mysql": store::within_a_transaction worker::servers_share_the_jobs;
        sqlite "sqlite": store::within_a_transaction worker::servers_share_the_jobs;
    }
}
