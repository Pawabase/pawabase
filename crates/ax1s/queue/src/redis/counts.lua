-- Returns now, ready, waiting, running, failed. Forgets lines that are empty.
local ready = 0
for _, line in ipairs(redis.call('SMEMBERS', key('lines'))) do
  local count = redis.call('ZCARD', key('ready:' .. line))
  if count == 0 then redis.call('SREM', key('lines'), line) end
  ready = ready + count
end
return { now, ready, redis.call('ZCARD', key('waiting')), redis.call('ZCARD', key('running')),
  redis.call('ZCARD', key('failed')) }
