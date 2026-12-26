# Sourced by lib.sh: sizes the instance to this server every time compose runs, so a small server is not overfilled and a large one is used. The rules are
# the all-in-one image's (docker/profile.sh): processes grow with the CPUs, Postgres with the memory. Here every part has a container of its own, so this adds
# each one's ceiling, and PgBouncer (not every process) holds the connections.
#
# A value in .env wins over what is worked out here: TABLO_WORKERS=6, PG_SHARED_BUFFERS=1GB, PAWABASE_MEM_DB=3g, ... Compose prefers the environment to
# .env, so the ones .env sets are read into it first.
for name in $(sed -n -E 's/^((PAWABASE_(PROFILE|CPUS|MEM_MB|PIDS|(MEM|CPU)_[A-Z_]+))|PG_[A-Z_]+|PGBOUNCER_[A-Z_]+|FLOWRUN_(WORKER|INLINE)_[A-Z]+|FUNCTIONS_AT_ONCE|[A-Z_]+_WORKERS)=.+/\1/p' .env); do
  export "$name=$(env_value "$name")"
done

cores=$(nproc)
connections=$(( 100 + cores * 25 )); [ "$connections" -le 1000 ] || connections=1000
export PG_MAX_CONNECTIONS="${PG_MAX_CONNECTIONS:-$connections}"
export PGBOUNCER_MAX_DB_CONNECTIONS="${PGBOUNCER_MAX_DB_CONNECTIONS:-$(( PG_MAX_CONNECTIONS - 40 ))}"   # the rest: LISTEN, the leader locks, a person with psql
export PGBOUNCER_POOL_SIZE="${PGBOUNCER_POOL_SIZE:-$(( PGBOUNCER_MAX_DB_CONNECTIONS / 3 ))}"
PAWABASE_SHARED=0   # each service is a container of its own
. docker/profile.sh >/dev/null

# Ceilings: they stop one runaway part from taking the server down; they are not reserved. About 300 MB a process, never under what each part had before.
ceiling() { default "PAWABASE_MEM_$1" "$(atleast $(( $2 * 300 )) "$3")m"; default "PAWABASE_CPU_$1" "$(atmost "$(atleast "$2" 1)" "$cores")"; }
default PAWABASE_MEM_DB "$(atleast $(( MEM_MB * 60 / 100 )) 512)m"; default PAWABASE_CPU_DB "$cores"
default PAWABASE_MEM_CACHE "$(atleast $(( MEM_MB / 16 )) 512)m"; default PAWABASE_CPU_CACHE 1
default PAWABASE_CPU_TABLO "$cores"; default PAWABASE_CPU_FLOWRUN "$cores"
ceiling TABLO "$TABLO_WORKERS" 1024
ceiling FLOWRUN $(( FLOWRUN_WORKERS + FLOWRUN_WORKER_PROCESSES )) 1024
for part in IDHUB REALTIME CONTROL LOGS; do count="${part}_WORKERS"; ceiling "$part" "${!count}" 768; done
ceiling STORAGE_API "$STORAGE_API_WORKERS" 512
ceiling MAIL "$MAIL_WORKERS" 512
default PAWABASE_MEM_FUNCTIONS "$(atleast $(( 250 + FUNCTIONS_AT_ONCE * 32 )) 512)m"   # few calls use all the memory they may
default PAWABASE_CPU_GATEWAY "$cores"
default PAWABASE_PIDS "$(atleast $(( cores * 64 )) 512)"
default PG_SHM "$(atleast $(( MEM_MB / 16 )) 64)m"   # where parallel queries share their work
