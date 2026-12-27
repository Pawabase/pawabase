-- ARGV: 'find' and an id, or 'failed', the id to start below (or ''), and how many.
local ids = { ARGV[2] }
if ARGV[1] == 'failed' then
  local below = ARGV[2] == '' and '+' or '(' .. ARGV[2]
  ids = redis.call('ZREVRANGEBYLEX', key('failed'), below, '-', 'LIMIT', 0, ARGV[3])
end
local jobs = {}
for _, id in ipairs(ids) do
  local job = redis.call('HMGET', key('job:' .. id), 'name', 'queue', 'state', 'payload',
    'priority', 'attempt', 'tries', 'error', 'due')
  if job[1] then
    table.insert(job, 1, id)
    jobs[#jobs + 1] = job
  end
end
return jobs
