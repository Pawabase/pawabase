//! What runs inside Redis, so that numbers, history and news can never disagree.

/// In front of each: gives a message the next number, keeps it, and tells everyone.
/// A message is kept under `number-milliseconds`.
const EMIT: &str = r"
local function emit(numbers, log, topic, fresh, count, keep, body)
  local era = redis.call('HGET', numbers, 'era')
  if not era then
    era = fresh
    redis.call('HSET', numbers, 'era', era)
    redis.call('DEL', log)
  end
  local number = redis.call('HINCRBY', numbers, 'number', 1)
  local time = redis.call('TIME')
  local id = string.format('%d-%.0f', number, time[1] * 1000 + math.floor(time[2] / 1000))
  redis.call('XADD', log, 'MAXLEN', count, id, 'm', body)
  redis.call('PEXPIRE', numbers, keep)
  redis.call('PEXPIRE', log, keep)
  redis.call('PUBLISH', topic, id .. '\n' .. era .. '\n' .. body)
  return era .. '-' .. number
end
";

/// Keys: numbers, log. Values: topic, fresh era, how many, how long, message.
const PUBLISH: &str = "return emit(KEYS[1], KEYS[2], ARGV[1], ARGV[2], ARGV[3], ARGV[4], ARGV[5])";

/// Keys: numbers, log. Values: how many.
pub const LOAD: &str = r"
local time = redis.call('TIME')
local now = string.format('%.0f', time[1] * 1000 + math.floor(time[2] / 1000))
local found = redis.call('HMGET', KEYS[1], 'era', 'number')
return {found[1] or '', found[2] or '0', now, redis.call('XREVRANGE', KEYS[2], '+', '-', 'COUNT', ARGV[1])}";

/// Keys of the rest: who is here, how often, numbers, log. A field is `server\nmember`.
/// Values: server, topic, fresh era, then for each member: id, what is said, message.
const ENTER: &str = r"
for i = 4, #ARGV, 3 do
  local field = ARGV[1] .. '\n' .. ARGV[i]
  local new = redis.call('HSET', KEYS[1], field, ARGV[i + 1])
  if new == 1 and redis.call('HINCRBY', KEYS[2], ARGV[i], 1) == 1 then
    emit(KEYS[3], KEYS[4], ARGV[2], ARGV[3], 256, 120000, ARGV[i + 2])
  end
end
redis.call('PEXPIRE', KEYS[1], 60000)
redis.call('PEXPIRE', KEYS[2], 60000)";

const GONE: &str = r"
local function gone(field, topic, fresh)
  if redis.call('HDEL', KEYS[1], field) == 0 then return end
  local id = string.sub(field, string.find(field, '\n', 1, true) + 1)
  if redis.call('HINCRBY', KEYS[2], id, -1) <= 0 then
    redis.call('HDEL', KEYS[2], id)
    emit(KEYS[3], KEYS[4], topic, fresh, 256, 120000, 'left\n\n\n' .. cjson.encode({id = id}))
  end
end
";

/// Values: server, topic, fresh era, id.
const LEAVE: &str = "gone(ARGV[1] .. '\\n' .. ARGV[4], ARGV[2], ARGV[3])";

/// Removes the members of servers that are no more, and gives the others.
/// Values: topic, fresh era, then every server that is alive.
const MEMBERS: &str = r"
local alive = {}
for i = 3, #ARGV do alive[ARGV[i]] = true end
local all, here = redis.call('HGETALL', KEYS[1]), {}
for i = 1, #all, 2 do
  local cut = string.find(all[i], '\n', 1, true)
  if alive[string.sub(all[i], 1, cut - 1)] then
    here[#here + 1] = string.sub(all[i], cut + 1)
    here[#here + 1] = all[i + 1]
  else
    gone(all[i], ARGV[1], ARGV[2])
  end
end
return here";

/// Says that this server is alive, and gives all that are. Values: server, or nothing.
pub const ALIVE: &str = r"
local now = tonumber(redis.call('TIME')[1])
if ARGV[1] ~= '' then redis.call('ZADD', KEYS[1], now, ARGV[1]) end
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - 30)
redis.call('EXPIRE', KEYS[1], 60)
return redis.call('ZRANGE', KEYS[1], 0, -1)";

pub fn publish() -> String {
    format!("{EMIT}{PUBLISH}")
}

pub fn enter() -> String {
    format!("{EMIT}{ENTER}")
}

pub fn leave() -> String {
    format!("{EMIT}{GONE}{LEAVE}")
}

pub fn members() -> String {
    format!("{EMIT}{GONE}{MEMBERS}")
}
