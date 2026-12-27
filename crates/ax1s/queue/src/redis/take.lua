-- ARGV: limit, lease, how long failed jobs are kept, the error of a lost job, the number of
-- queues, the queues, the names. Returns the time until the next job is due, or -1, and the jobs.
local limit, lease, keep, lost = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3]), ARGV[4]
local queues = tonumber(ARGV[5])

for _, id in ipairs(redis.call('ZRANGEBYSCORE', key('waiting'), '-inf', now, 'LIMIT', 0, 500)) do
  redis.call('ZREM', key('waiting'), id)
  restart(id, 0)
end
for _, id in ipairs(redis.call('ZRANGEBYSCORE', key('running'), '-inf', now, 'LIMIT', 0, 500)) do
  redis.call('ZREM', key('running'), id)
  local at = redis.call('HMGET', key('job:' .. id), 'attempt', 'tries')
  if at[1] then
    if tonumber(at[1]) >= tonumber(at[2]) then fail(id, lost) else restart(id, 0) end
  end
end
local old = redis.call('ZRANGEBYSCORE', key('failed_at'), '-inf', whole(now - keep), 'LIMIT', 0, 100)
for _, id in ipairs(old) do delete(id) end

local ids = {}
for q = 6, 5 + queues do
  local room = limit - #ids
  if room <= 0 then break end
  if #ARGV == 6 + queues then
    local popped = redis.call('ZPOPMIN', key('ready:' .. ARGV[q] .. '\n' .. ARGV[#ARGV]), room)
    for i = 1, #popped, 2 do ids[#ids + 1] = popped[i] end
  else
    -- The first of each name, and of these the first of all.
    local firsts = {}
    for n = 6 + queues, #ARGV do
      local line = key('ready:' .. ARGV[q] .. '\n' .. ARGV[n])
      local found = redis.call('ZRANGE', line, 0, room - 1, 'WITHSCORES')
      for i = 1, #found, 2 do
        firsts[#firsts + 1] = { id = found[i], score = tonumber(found[i + 1]), line = line }
      end
    end
    table.sort(firsts, function(a, b)
      if a.score ~= b.score then return a.score < b.score end
      return a.id < b.id
    end)
    for i = 1, math.min(room, #firsts) do
      redis.call('ZREM', firsts[i].line, firsts[i].id)
      ids[#ids + 1] = firsts[i].id
    end
  end
end

local jobs, running = {}, {}
local ends = whole(now + lease)
for _, id in ipairs(ids) do
  local job = key('job:' .. id)
  local at = redis.call('HMGET', job, 'turn', 'attempt', 'name', 'payload', 'tries', 'timeout')
  if at[1] then
    local turn, attempt = at[1] + 1, at[2] + 1
    redis.call('HSET', job, 'state', 'running', 'due', ends, 'turn', turn, 'attempt', attempt)
    running[#running + 1] = ends
    running[#running + 1] = id
    jobs[#jobs + 1] = { id, turn, attempt, at[3], at[4], at[5], at[6] }
  end
end

if #jobs > 0 then redis.call('ZADD', key('running'), unpack(running)) end

local next = -1
if #ids < limit then
  redis.call('SET', key('idle'), 1)
  for _, list in ipairs({ 'waiting', 'running' }) do
    local first = redis.call('ZRANGE', key(list), 0, 0, 'WITHSCORES')
    if first[2] then
      local wait = math.max(0, tonumber(first[2]) - now)
      if next < 0 or wait < next then next = wait end
    end
  end
end
return { next, jobs }
