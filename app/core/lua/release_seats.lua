local owner = ARGV[1]
local channel = ARGV[2]
local event = ARGV[3]
local released = 0
local metadata_key = KEYS[#KEYS]

for i = 1, #KEYS - 1 do
    if redis.call("GET", KEYS[i]) == owner then
        redis.call("DEL", KEYS[i])
        released = released + 1
    end
end

local metadata = redis.call("GET", metadata_key)
if metadata then
    local decoded = cjson.decode(metadata)
    if decoded.owner == owner then
        redis.call("DEL", metadata_key)
    end
end

redis.call("PUBLISH", channel, event)
return released
