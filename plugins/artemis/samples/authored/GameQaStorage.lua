-- Gameplay persistence for the fixed authored scene; independent of bridge acknowledgements.
local M = {}
local path = 'savedata/gameqa-progress.sav'
function M.load()
    local file, _, code = io.open(path, 'rb')
    if not file then return nil, code==2 and 'missing' or 'read_failed' end
    local raw = file:read(129)
    file:close()
    local text = raw and raw:match('^GQA_SAVE1 (%d+)\n$')
    local x = text and tonumber(text)
    if not x or x~=math.floor(x) or x<80 or x>540 or tostring(x)~=text then
        return nil, 'invalid'
    end
    return x, 'loaded'
end
function M.save(x)
    local file = io.open(path..'.next', 'wb')
    if not file then return false, 'write_failed' end
    local written = file:write(string.format('GQA_SAVE1 %d\n', x))
    local closed = file:close()
    if not written or not closed then return false, 'write_failed' end
    local previous = io.open(path, 'rb')
    if previous then
        previous:close()
        os.remove(path..'.previous')
        if not os.rename(path, path..'.previous') then return false, 'write_failed' end
    end
    if not os.rename(path..'.next', path) then
        if previous then os.rename(path..'.previous', path) end
        return false, 'write_failed'
    end
    return true, 'saved'
end
return M
