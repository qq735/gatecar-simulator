import os
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from gatecar_plugins.assembly import Application
from test_workbench_viewport import browser_configuration,ROOT

def test_import_folder_compile_merge_undo_and_reload(tmp_path):
    project=tmp_path/'my-project'
    documents={
        'src/controller.c':'''#include "gatecar_api_v2.h"
#include "speed.h"
void gatecar_reset(void) {}
void gatecar_step(const GateCarInputV2 *input, GateCarOutputV2 *output) {
    (void)input; output->speed_m_s=target_speed(); output->enabled=1;
}
''',
        'include/speed.h':'#ifndef SPEED_H\n#define SPEED_H\ndouble target_speed(void);\n#endif\n',
        'lib/speed.c':'#include "speed.h"\ndouble target_speed(void) { return .25; }\n',
        'README.txt':'Not a source file',
    }
    for name,text in documents.items():
        path=project/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(text,encoding='utf-8')
    with Application(browser_configuration(tmp_path/'app'),ROOT/'examples') as app,sync_playwright() as p:
        browser=p.chromium.launch()
        try:
            page=browser.new_page(viewport={'width':1500,'height':1000})
            errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            page.goto(app.kernel.root.get('transport.http').endpoint)
            page.get_by_role('button',name='代码工作区',exact=True).click()
            frame=page.locator('iframe[data-workbench-page="simulation"]').element_handle().content_frame()
            expect(frame.locator('#importWorkspaceFolder')).to_be_enabled()
            with page.expect_file_chooser() as chooser:frame.locator('#importWorkspaceFolder').click()
            chooser.value.set_files(str(project))
            expect(frame.locator('#editorStatus')).to_contain_text('已导入 3 个文件')
            assert set(frame.locator('#workspaceFiles button').all_text_contents())=={'include/speed.h','lib/speed.c','src/controller.c'}
            assert frame.locator('#editorFileName').inner_text()=='src/controller.c'
            assert frame.locator('.cm-content span').count()>3
            assert frame.locator('.cm-content span').evaluate_all('nodes=>new Set(nodes.map(n=>getComputedStyle(n).color)).size')>1
            frame.locator('#compileWorkspace').click()
            expect(frame.locator('#editorStatus')).to_contain_text('编译成功',timeout=20000)
            frame.wait_for_function('()=>window.__threewheelTest.state.state.speed_m_s>0')
            if output:=os.environ.get('GATECAR_EVIDENCE_DIR'):
                directory=Path(output);directory.mkdir(parents=True,exist_ok=True)
                page.screenshot(path=str(directory/'workspace-folder-import.png'))
            frame.locator('#pause').click(force=True)
            # Importing individual files merges into the current project.
            extra=tmp_path/'extra.h';extra.write_bytes('// 本机头文件\n#define EXTRA 1\n'.encode('gb18030'))
            with page.expect_file_chooser() as chooser:frame.locator('#importWorkspaceFiles').click()
            chooser.value.set_files(str(extra))
            expect(frame.locator('#editorStatus')).to_contain_text('已合并到工作区')
            expect(frame.locator('.cm-content')).to_contain_text('本机头文件')
            assert frame.locator('#workspaceFiles button').count()==4
            frame.locator('#undoWorkspaceImport').click()
            assert frame.locator('#workspaceFiles button').count()==3
            # Reject a whole bad import without altering the current draft.
            with page.expect_file_chooser() as chooser:frame.locator('#importWorkspaceFiles').click()
            chooser.value.set_files([dict(name='good.h',mimeType='text/plain',buffer=b'#define GOOD 1'),dict(name='bad name.c',mimeType='text/plain',buffer=b'int x;')])
            expect(frame.locator('#editorStatus')).to_contain_text('导入未完成')
            assert frame.locator('#workspaceFiles button').count()==3
            page.reload();page.get_by_role('button',name='代码工作区',exact=True).click()
            frame=page.locator('iframe[data-workbench-page="simulation"]').element_handle().content_frame()
            expect(frame.locator('#workspaceFiles button')).to_have_count(3)
            assert set(frame.locator('#workspaceFiles button').all_text_contents())=={'src/controller.c','include/speed.h','lib/speed.c'}
            for name,text in documents.items():assert (project/name).read_text(encoding='utf-8')==text
            assert not errors,errors
        finally:browser.close()
