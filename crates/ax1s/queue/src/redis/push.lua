-- ARGV: nine for each job. Returns for each the id that is there, which is its own unless its
-- unique key was in use.
local there, lines = {}, {}
for i = 1, #ARGV, 9 do
  local id, name, queue = ARGV[i], ARGV[i + 1], ARGV[i + 2]
  local priority, unique = ARGV[i + 4], ARGV[i + 7]
  if unique ~= '' and redis.call('HSETNX', key('unique'), unique, id) == 0 then
    there[#there + 1] = redis.call('HGET', key('unique'), unique)
  else
    -- "+5000" is a wait, and a plain number is a time.
    local when = ARGV[i + 8]
    local wait = tonumber(when)
    if string.sub(when, 1, 1) ~= '+' then wait = wait - now end
    wait = math.max(0, wait)
    redis.call('HSET', key('job:' .. id), 'name', name, 'queue', queue, 'payload', ARGV[i + 3],
      'priority', priority, 'tries', ARGV[i + 5], 'timeout', ARGV[i + 6], 'unique', unique,
      'attempt', 0, 'turn', 0, 'error', '', 'state', wait > 0 and 'waiting' or 'ready',
      'due', whole(now + wait))
    if wait > 0 then
      redis.call('ZADD', key('waiting'), whole(now + wait), id)
    else
      local line = queue .. '\n' .. name
      redis.call('ZADD', key('ready:' .. line), whole(-priority), id)
      if not lines[line] then
        lines[line] = true
        redis.call('SADD', key('lines'), line)
      end
    end
    there[#there + 1] = id
  end
end
wake()
return there
