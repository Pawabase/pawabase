# Sourced by docker/aio/entrypoint.sh (the all-in-one image) and docker/vm/sizes.sh (a server running compose): sizes everything to what may be used.
# Reads the CPU and memory limits of the container it runs in (the whole machine when there are none), picks a profile, and exports the settings.
#
#   tiny      up to 1.5 GB of memory, or less than one CPU   jobs run inside flowrun, small Postgres
#   small     up to 3.5 GB                                   a larger Postgres
#   standard  more                                           grows with the machine: processes with its CPUs, Postgres with its memory
#
# In the all-in-one image, up to 4 CPUs, the processes are all the same and each runs every service: one per CPU (PAWABASE_SHARED). Above that, and on a
# server running compose, each service has processes of its own.
#
# Limits are read when the container starts: after resizing it, restart it. Where a platform hides them, say them: PAWABASE_MEM_MB, PAWABASE_CPUS.
#
# PAWABASE_PROFILE picks one by name. Any single setting below can be given to the container (-e PG_SHARED_BUFFERS=128MB) and then wins.

mem_limit_mb() {
  local total limit file
  total=$(awk '/^MemTotal/{print int($2/1024)}' /proc/meminfo)
  for file in /sys/fs/cgroup/memory.max /sys/fs/cgroup/memory/memory.limit_in_bytes; do
    [ -r "$file" ] || continue
    limit=$(cat "$file")
    case "$limit" in ''|*[!0-9]*) break ;; esac   # "max": no limit
    limit=$(awk -v b="$limit" 'BEGIN{printf "%d", b/1048576}')
    [ "$limit" -gt 0 ] && [ "$limit" -lt "$total" ] && total=$limit
    break
  done
  echo "$total"
}

# in hundredths of a CPU: 50 is half of one
cpu_limit() {
  local total quota period
  total=$(( $(nproc) * 100 )); quota=max; period=100000
  if [ -r /sys/fs/cgroup/cpu.max ]; then read -r quota period < /sys/fs/cgroup/cpu.max || true
  elif [ -r /sys/fs/cgroup/cpu/cpu.cfs_quota_us ]; then quota=$(cat /sys/fs/cgroup/cpu/cpu.cfs_quota_us); period=$(cat /sys/fs/cgroup/cpu/cpu.cfs_period_us); fi
  case "$quota" in ''|*[!0-9]*) ;; *) [ $(( quota * 100 / period )) -lt "$total" ] && total=$(( quota * 100 / period )) ;; esac
  echo "$total"
}

atleast() { [ "$1" -gt "$2" ] && echo "$1" || echo "$2"; }
atmost() { [ "$1" -lt "$2" ] && echo "$1" || echo "$2"; }
default() { [ -n "${!1:-}" ] || printf -v "$1" '%s' "$2"; export "${1?}"; }   # keep what the container was given, else use this

MEM_MB="${PAWABASE_MEM_MB:-$(mem_limit_mb)}"
if [ -n "${PAWABASE_CPUS:-}" ]; then CPU=$(awk -v c="$PAWABASE_CPUS" 'BEGIN{printf "%d", c*100}'); else CPU=$(cpu_limit); fi
CORES=$(( CPU / 100 )); [ "$CORES" -ge 1 ] || CORES=1
if [ -z "${PAWABASE_PROFILE:-}" ]; then
  if [ "$MEM_MB" -le 1536 ] || [ "$CPU" -lt 100 ]; then PAWABASE_PROFILE=tiny
  elif [ "$MEM_MB" -le 3584 ]; then PAWABASE_PROFILE=small
  else PAWABASE_PROFILE=standard; fi
fi

# How many processes: at the standard size each service gets a share of the CPUs (the data API the most), and all of them together may take about
# 40% of the memory at roughly 100 MB each; the rest is for Postgres and the work itself.
SHARE=$CORES
if [ "$PAWABASE_PROFILE" = standard ]; then
  fits=$(( MEM_MB * 40 / 100 / 100 * 8 / 16 ))   # the shares below add up to two processes per CPU
  SHARE=$(atmost "$CORES" "$(atleast "$fits" 1)")
fi
workers() { [ "$PAWABASE_PROFILE" = standard ] && atleast $(( SHARE * $1 / 8 )) 1 || echo 1; }   # $1: eighths of a process per CPU
least=1; [ "$PAWABASE_PROFILE" = standard ] && least=2
default TABLO_WORKERS "${AIO_WORKERS:-$(atleast "$(workers 4)" $least)}"
for part in IDHUB REALTIME; do default "${part}_WORKERS" "${AIO_WORKERS:-$(workers 2)}"; done
for part in CONTROL STORAGE_API MAIL LOGS FLOWRUN; do default "${part}_WORKERS" "${AIO_WORKERS:-$(workers 1)}"; done
default FLOWRUN_WORKER_PROCESSES "$(workers 1)"
# How many functions run at the same time; more wait their turn. Each may use 64 MB, few do.
case "$PAWABASE_PROFILE" in tiny) default FUNCTIONS_AT_ONCE 2 ;; small) default FUNCTIONS_AT_ONCE 4 ;; *) default FUNCTIONS_AT_ONCE "$(atmost "$(atleast $(( MEM_MB / 400 )) 4)" 50)" ;; esac
PROCESSES=$(( TABLO_WORKERS + IDHUB_WORKERS + REALTIME_WORKERS + FLOWRUN_WORKERS + CONTROL_WORKERS + STORAGE_API_WORKERS + MAIL_WORKERS + LOGS_WORKERS + 1 ))   # and functions, always one
[ "$PAWABASE_PROFILE" = tiny ] || PROCESSES=$(( PROCESSES + FLOWRUN_WORKER_PROCESSES ))   # tiny runs jobs inside flowrun

# PAWABASE_SHARED: how many processes run all the services together, or 0 to give each service its own. One uses about 220 MB; together they may take
# about 40% of the memory. SQLite lets one process write at a time, so there it is always one.
if [ "$PAWABASE_PROFILE" = tiny ]; then default PAWABASE_SHARED 1
elif [ "$CORES" -le 4 ]; then default PAWABASE_SHARED "$(atmost "$CORES" "$(atleast $(( MEM_MB * 40 / 100 / 220 )) 1)")"
else default PAWABASE_SHARED 0; fi
case "$PAWABASE_SHARED" in *[!0-9]*) echo "pawabase: PAWABASE_SHARED is a number of processes, not '$PAWABASE_SHARED'"; exit 1 ;; esac
if [ "${PAWABASE_DB:-postgres}" = sqlite ] && [ "$PAWABASE_SHARED" -gt 1 ]; then PAWABASE_SHARED=1; fi
if [ "$PAWABASE_SHARED" -gt 0 ]; then   # each process holds the connections of every service, and takes jobs too
  default FLOWRUN_INLINE_WORKER true; default FLOWRUN_INLINE_SCHEDULER true
  default DB_POOL_SIZE 1; default DB_MAX_OVERFLOW 5
  default PG_MAX_CONNECTIONS $(( PAWABASE_SHARED * 100 ))
fi

case "$PAWABASE_PROFILE" in
  tiny)
    default FLOWRUN_INLINE_WORKER true; default FLOWRUN_INLINE_SCHEDULER true   # two Python processes fewer
    default FLOWRUN_WORKER_CONCURRENCY 4
    default DB_POOL_SIZE 1; default DB_MAX_OVERFLOW 5                            # connections kept open per process, and how many more when busy
    default PG_SHARED_BUFFERS 64MB; default PG_CACHE_SIZE 256MB; default PG_WORK_MEM 2MB; default PG_MAINTENANCE_MEM 32MB
    default PG_MAX_CONNECTIONS 100; default PG_MAX_WAL 512MB; default PG_PARALLEL 0
    default GOMEMLIMIT 64MiB; default NODE_OPTIONS "--max-old-space-size=96" ;;
  small)
    default FLOWRUN_INLINE_SCHEDULER true
    default FLOWRUN_WORKER_CONCURRENCY 8
    default DB_POOL_SIZE 2; default DB_MAX_OVERFLOW 6
    default PG_SHARED_BUFFERS 128MB; default PG_CACHE_SIZE 768MB; default PG_WORK_MEM 4MB; default PG_MAINTENANCE_MEM 64MB
    default PG_MAX_CONNECTIONS 200; default PG_MAX_WAL 1GB; default PG_PARALLEL 0 ;;
  standard)
    default FLOWRUN_WORKER_CONCURRENCY 16
    default DB_POOL_SIZE 2; default DB_MAX_OVERFLOW 6
    default PG_SHARED_BUFFERS "$(atmost $(( MEM_MB / 5 )) 16384)MB"; default PG_CACHE_SIZE "$(( MEM_MB / 2 ))MB"
    default PG_WORK_MEM "$(atmost "$(atleast $(( MEM_MB / 1024 )) 4)" 64)MB"; default PG_MAINTENANCE_MEM "$(atmost $(( MEM_MB / 32 )) 2048)MB"
    default PG_MAX_CONNECTIONS $(( PROCESSES * 16 + 50 ))   # what every process may open at its busiest
    default PG_MAX_WAL "$(atmost "$(atleast $(( MEM_MB / 8 )) 1024)" 8192)MB"; default PG_PARALLEL "$(atmost $(( CORES / 4 )) 4)" ;;
  *) echo "pawabase: PAWABASE_PROFILE is tiny, small or standard, not '$PAWABASE_PROFILE'"; exit 1 ;;
esac
export MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX:-2}" PAWABASE_PROFILE   # glibc otherwise keeps a memory pool per thread

# PAWABASE_OFF leaves optional parts out: -e PAWABASE_OFF=studio,realtime
PAWABASE_OFF="${PAWABASE_OFF:-}"; export PAWABASE_OFF
for part in ${PAWABASE_OFF//,/ }; do
  case "$part" in studio|realtime|logs|flowrun|mail|functions) ;; *) echo "pawabase: PAWABASE_OFF can name studio, realtime, logs, flowrun, mail and functions, not '$part'"; exit 1 ;; esac
done

# PAWABASE_DB=sqlite keeps the project in SQLite files (/data/sqlite) and runs no Postgres.
PAWABASE_DB="${PAWABASE_DB:-postgres}"; export PAWABASE_DB
case "$PAWABASE_DB" in
  postgres|sqlite) ;;
  *) echo "pawabase: PAWABASE_DB is postgres or sqlite, not '$PAWABASE_DB'"; exit 1 ;;
esac
for part in ${PAWABASE_OFF//,/ }; do   # a part left out runs no processes
  case "$part" in
    realtime) PROCESSES=$(( PROCESSES - REALTIME_WORKERS )) ;;
    mail) PROCESSES=$(( PROCESSES - MAIL_WORKERS )) ;;
    logs) PROCESSES=$(( PROCESSES - LOGS_WORKERS )) ;;
    functions) PROCESSES=$(( PROCESSES - 1 )) ;;
    flowrun) PROCESSES=$(( PROCESSES - FLOWRUN_WORKERS )); [ "$PAWABASE_PROFILE" = tiny ] || PROCESSES=$(( PROCESSES - FLOWRUN_WORKER_PROCESSES )) ;;
  esac
done

[ "$PAWABASE_SHARED" = 0 ] || PROCESSES=$PAWABASE_SHARED
if [ "$PAWABASE_DB" = sqlite ]; then HOLDS="SQLite files"; else HOLDS="Postgres cache $PG_SHARED_BUFFERS"; fi
echo "pawabase: $MEM_MB MB and $((CPU / 100)).$(printf %02d $((CPU % 100))) CPU: profile $PAWABASE_PROFILE, $PROCESSES $([ "$PAWABASE_SHARED" = 0 ] && echo service || echo shared) process$([ "$PROCESSES" = 1 ] || echo es), $HOLDS${PAWABASE_OFF:+, without $PAWABASE_OFF}"
