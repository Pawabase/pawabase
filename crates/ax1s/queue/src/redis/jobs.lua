-- What every script starts with. KEYS[1] is the root of all keys, such as "{ax1s}:".
--
--   job:<id>             hash    the job
--   ready:<queue>\n<name> zset    minus the priority; ids of one score sort by age
--   lines                set     which ready:* there are
--   waiting, running     zset    when it is due, when the lease ends
--   failed, failed_at    zset    all with score 0, to page by id; when it failed
--   unique               hash    unique key -> id
--   idle                 string  there while a worker waits to be woken
local root = KEYS[1]
local clock = redis.call('TIME')
local now = clock[1] * 1000 + math.floor(clock[2] / 1000)

local function key(name) return root .. name end
local function whole(number) return string.format('%.0f', number) end

local function wake()
  if redis.call('DEL', key('idle')) == 1 then
    redis.call('PUBLISH', key('wake'), '')
  end
end

-- Puts a job that is in no list where it can be taken, now or later.
local function start(id, queue, name, priority, wait)
  if wait <= 0 then
    local line = queue .. '\n' .. name
    redis.call('ZADD', key('ready:' .. line), whole(-priority), id)
    redis.call('SADD', key('lines'), line)
    redis.call('HSET', key('job:' .. id), 'state', 'ready', 'due', whole(now))
  else
    redis.call('ZADD', key('waiting'), whole(now + wait), id)
    redis.call('HSET', key('job:' .. id), 'state', 'waiting', 'due', whole(now + wait))
  end
end

-- The same for a job whose place has to be looked up. A job that is gone stays gone.
local function restart(id, wait)
  local at = redis.call('HMGET', key('job:' .. id), 'queue', 'name', 'priority')
  if at[1] then start(id, at[1], at[2], tonumber(at[3]), wait) end
end

local function free(id)
  local unique = redis.call('HGET', key('job:' .. id), 'unique')
  if unique and unique ~= '' then redis.call('HDEL', key('unique'), unique) end
end

local function fail(id, why)
  free(id)
  redis.call('HSET', key('job:' .. id),
    'state', 'failed', 'due', whole(now), 'error', why, 'unique', '')
  redis.call('ZADD', key('failed'), 0, id)
  redis.call('ZADD', key('failed_at'), whole(now), id)
end

-- Takes a job out of the list it is in, and says which that was.
local function unlist(id)
  local at = redis.call('HMGET', key('job:' .. id), 'state', 'queue', 'name')
  if at[1] == 'ready' then
    redis.call('ZREM', key('ready:' .. at[2] .. '\n' .. at[3]), id)
  elseif at[1] == 'failed' then
    redis.call('ZREM', key('failed'), id)
    redis.call('ZREM', key('failed_at'), id)
  elseif at[1] then
    redis.call('ZREM', key(at[1]), id)
  end
  return at[1]
end

local function delete(id)
  unlist(id)
  free(id)
  redis.call('DEL', key('job:' .. id))
end

-- Whether this is the turn in which the job runs now.
local function held(id, turn)
  local at = redis.call('HMGET', key('job:' .. id), 'state', 'turn')
  return at[1] == 'running' and at[2] == turn
end

