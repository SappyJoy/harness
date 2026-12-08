-- Runs inside the user's nvim (open_stop.py sends it through the nvim server):
-- opens `file` at `line` in a normal window, the cursor on `symbol` when the line has it,
-- so that gd and grr work from there. Returns what it did, as text.
return function(file, line, symbol)
  local function normal(win)
    local buf = vim.api.nvim_win_get_buf(win)
    return vim.api.nvim_win_get_config(win).relative == '' and vim.bo[buf].buftype == ''
  end
  local function first(wins, accept)
    for _, win in ipairs(wins) do
      if normal(win) and (not accept or accept(win)) then
        return win
      end
    end
  end
  local function shows_file(win)
    return vim.fs.normalize(vim.api.nvim_buf_get_name(vim.api.nvim_win_get_buf(win))) == vim.fs.normalize(file)
  end

  vim.cmd.stopinsert() -- the user may be typing in a Claude terminal
  local tab_wins = vim.api.nvim_tabpage_list_wins(0)
  local target = first(tab_wins, shows_file) or first(vim.api.nvim_list_wins(), shows_file)
  target = target or first { vim.api.nvim_get_current_win() } or first(tab_wins) or first(vim.api.nvim_list_wins())
  if not target then
    vim.cmd.tabnew()
    target = vim.api.nvim_get_current_win()
  end
  vim.api.nvim_set_current_win(target)
  if not shows_file(target) then
    vim.cmd('hide edit ' .. vim.fn.fnameescape(file)) -- a modified buffer is hidden, not lost
  end

  local last = vim.api.nvim_buf_line_count(0)
  local row = math.min(line, last)
  local text = vim.api.nvim_buf_get_lines(0, row - 1, row, false)[1] or ''
  local from = symbol ~= '' and text:find(symbol, 1, true) or text:find '%S' or 1
  vim.api.nvim_win_set_cursor(0, { row, from - 1 })
  vim.cmd 'normal! zz'

  if line > last then
    return ('opened, but the file has only %d lines'):format(last)
  elseif symbol ~= '' and not text:find(symbol, 1, true) then
    return ('opened, but "%s" is not on line %d'):format(symbol, line)
  end
  return 'opened'
end
