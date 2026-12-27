-- ARGV: lease, then id and turn for each job. Returns the places, from 0, of those that
-- are not held in this turn.
local ends, lost = whole(now + tonumber(ARGV[1])), {}
for i = 2, #ARGV, 2 do
  if held(ARGV[i], ARGV[i + 1]) then
    redis.call('ZADD', key('running'), ends, ARGV[i])
    redis.call('HSET', key('job:' .. ARGV[i]), 'due', ends)
  else
    lost[#lost + 1] = i / 2 - 1
  end
end
return lost
