"""固定自写场景的原生 SOL 导出与 Ruffle 原生导入，不写浏览器存储。"""
from base64 import b64decode
from pathlib import Path
import struct
import time

from gameqakit.admission import no_links
from gameqakit.sessions import replace_file

NAME = 'gameqa-progress.sol'
PREFIX = bytes.fromhex('00bf0000002c5443534f000400000000000f67616d6571612d70726f67726573730000000000017800')
READ_SAVE = "localStorage.getItem('127.0.0.1//gameqa-progress')"


def validate_sol(raw):
    if (not isinstance(raw, bytes) or len(raw) != 50 or raw[:41] != PREFIX or raw[-1:] != b'\0'):
        raise ValueError('仅接受固定自写 Flash 场景的原生 SOL')
    x = struct.unpack('>d', raw[41:49])[0]
    if x not in (40, 128, 216):
        raise ValueError('Flash SOL 进度无效')
    return int(x)


def import_path(runtime):
    root = Path(runtime)
    path = root / NAME
    no_links(path)
    if root.exists() and (not root.is_dir() or {item.name for item in root.iterdir()} - {NAME}):
        raise ValueError('Flash 存档目录含未登记的文件')
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size != 50:
        raise ValueError('Flash SOL 必须是固定结构的普通文件')
    validate_sol(path.read_bytes())
    return path


def export_sol(runtime, encoded, *, expected=None):
    if not isinstance(encoded, str) or len(encoded) != 68:
        raise ValueError('Flash 原生存档未生成或格式无效')
    raw = b64decode(encoded, validate=True)
    x = validate_sol(raw)
    if expected is not None and x != expected:
        raise ValueError('Flash 原生存档与动作画面不一致')
    path = Path(runtime) / NAME
    temporary = path.with_suffix('.sol.next')
    no_links(path)
    no_links(temporary)
    path.parent.mkdir(exist_ok=True)
    created = False
    try:
        with temporary.open('xb') as stream:
            created = True
            stream.write(raw)
        replace_file(temporary, path)
    finally:
        if created:
            temporary.unlink(missing_ok=True)
    return x


def native_import(call, tab, path, deadline):
    """启动期只向当前私有标签的原生存档控件提供固定名文件。"""
    def evaluate(expression):
        result = call('Runtime.evaluate', {'expression': expression, 'returnByValue': True}, session=tab)
        if result.get('exceptionDetails'):
            raise ValueError('Ruffle 原生存档界面执行失败')
        return result['result'].get('value')

    def wait(expression):
        while time.monotonic() < deadline:
            if evaluate(expression):
                return
            time.sleep(.02)
        raise TimeoutError('Ruffle 原生存档导入超过启动期限')

    wait("document.querySelector('ruffle-player')?.shadowRoot && !!localStorage.getItem('127.0.0.1//gameqa-progress')")
    for kind, buttons in (('mousePressed', 2), ('mouseReleased', 0)):
        call('Input.dispatchMouseEvent', dict(type=kind, x=20, y=20, button='right',
             buttons=buttons, clickCount=1), session=tab)
    clicked = evaluate("""(() => {
        const root = document.querySelector('ruffle-player').shadowRoot;
        const item = [...root.querySelectorAll('#context-menu li')].find(
            item => /save|打开存档管理器/i.test(item.textContent));
        if (!item) return false;
        item.click();
        return true;
    })()""")
    if not clicked:
        raise ValueError('Ruffle 原生存档菜单不可用')
    wait("!!document.querySelector('ruffle-player').shadowRoot.querySelector('input.replace-save')")
    result = call('Runtime.evaluate', {'expression': "document.querySelector('ruffle-player').shadowRoot"
                  ".querySelector('input.replace-save')"}, session=tab)
    object_id = result['result'].get('objectId')
    if not object_id:
        raise ValueError('Ruffle 原生存档控件不可用')
    call('DOM.setFileInputFiles', {'files': [str(path)], 'objectId': object_id}, session=tab)
    # 文件读取和原生确认框是异步操作；等待本标签事件，不能用固定延时猜测完成。
    while time.monotonic() < deadline:
        try:
            call('Page.handleJavaScriptDialog', {'accept': True}, session=tab)
            return
        except RuntimeError as error:
            if 'No dialog is showing' not in str(error):
                raise
        time.sleep(.02)
    raise TimeoutError('Ruffle 原生存档确认超过启动期限')
