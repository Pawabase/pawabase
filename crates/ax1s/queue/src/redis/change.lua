-- ARGV: what to do, and an id or a time. Returns how many jobs it changed. For those that go in
-- steps of a thousand, it is called until that is less.
local what, about = ARGV[1], ARGV[2]

if what == 'replay' then
  if redis.call('ZSCORE', key('failed'), about) == false then return 0 end
  unlist(about)
  redis.call('HSET', key('job:' .. about), 'attempt', 0)
  restart(about, 0)
  wake()
  return 1
elseif what == 'replay_all' then
  local ids = redis.call('ZRANGEBYSCORE', key('failed_at'), '-inf', about, 'LIMIT', 0, 1000)
  for _, id in ipairs(ids) do
    unlist(id)
    redis.call('HSET', key('job:' .. id), 'attempt', 0)
    restart(id, 0)
  end
  wake()
  return #ids
elseif what == 'forget' or what == 'cancel' then
  local state = redis.call('HGET', key('job:' .. about), 'state')
  if not state or (state == 'failed') ~= (what == 'forget') then return 0 end
  delete(about)
  return 1
elseif what == 'clear' then
  local lists = { 'waiting', 'running', 'failed' }
  for _, line in ipairs(redis.call('SMEMBERS', key('lines'))) do
    lists[#lists + 1] = 'ready:' .. line
  end
  local gone = 0
  for _, list in ipairs(lists) do
    local ids = redis.call('ZRANGE', key(list), 0, 999 - gone)
    for _, id in ipairs(ids) do delete(id) end
    gone = gone + #ids
    if gone == 1000 then break end
  end
  return gone
end
return redis.error_reply('unknown change')
