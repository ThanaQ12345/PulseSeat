local owner = ARGV[1]
local ttl = tonumber(ARGV[2])
local metadata = ARGV[3]
local channel = ARGV[4]
local event = ARGV[5]
local metadata_key = KEYS[#KEYS]

for i = 1, #KEYS - 1 do
    local current_owner = redis.call("GET", KEYS[i])
    if current_owner and current_owner ~= owner then
        return i
    end
end

for i = 1, #KEYS - 1 do
    redis.call("SET", KEYS[i], owner, "EX", ttl)
end
redis.call("SET", metadata_key, metadata, "EX", ttl)
redis.call("PUBLISH", channel, event)
return 0
