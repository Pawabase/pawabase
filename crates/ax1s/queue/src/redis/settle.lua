-- ARGV: five for each job: id, turn, what, wait, error.
local again = false
for i = 1, #ARGV, 5 do
  local id, what = ARGV[i], ARGV[i + 2]
  local at = redis.call('HMGET', key('job:' .. id), 'state', 'turn', 'unique')
  if at[1] == 'running' and at[2] == ARGV[i + 1] then
    redis.call('ZREM', key('running'), id)
    if what == 'done' then
      if at[3] ~= '' then redis.call('HDEL', key('unique'), at[3]) end
      redis.call('DEL', key('job:' .. id))
    elseif what == 'failed' then
      fail(id, ARGV[i + 4])
    else
      if what == 'retry' then
        redis.call('HSET', key('job:' .. id), 'error', ARGV[i + 4])
      else
        redis.call('HINCRBY', key('job:' .. id), 'attempt', -1)
      end
      restart(id, tonumber(ARGV[i + 3]))
      again = true
    end
  end
end
if again then wake() end
