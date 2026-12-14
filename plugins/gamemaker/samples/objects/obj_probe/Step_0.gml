probe_step += 1;
var previous_confirm = probe_confirm;
var previous_cancel = probe_cancel;
probe_right = keyboard_check(vk_right);
probe_confirm = keyboard_check(vk_enter);
probe_cancel = keyboard_check(vk_escape);
probe_focus = window_has_focus();
if (probe_right) x = min(x + 2, 580);
if (probe_confirm && !previous_confirm) {
    var save_file = file_text_open_write(probe_save_path);
    file_text_write_string(save_file, json_stringify({x: x}));
    file_text_close(save_file);
}
if (probe_cancel && !previous_cancel) probe_storage_error = "missing: " + probe_save_path;
if (probe_cancel && !previous_cancel && file_exists(probe_save_path)) {
    var load_file = file_text_open_read(probe_save_path);
    var saved_text = file_text_read_string(load_file);
    file_text_close(load_file);
    try {
        var saved = json_parse(saved_text);
        if (is_struct(saved) && variable_struct_exists(saved, "x") && is_real(saved.x)
            && saved.x >= 0 && saved.x <= 580) {
            x = saved.x;
            probe_storage_error = false;
        } else {
            probe_storage_error = "invalid data: " + saved_text;
        }
    } catch (error) {
        probe_storage_error = string(error);
    }
}
window_set_caption("GQK_GM_PROBE_20261119 step=" + string(probe_step) + " x=" + string(x) + " right=" + string(probe_right) + " focus=" + string(probe_focus));
