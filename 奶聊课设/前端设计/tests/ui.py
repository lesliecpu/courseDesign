"""无界面 Qt WebEngine 回归；只加载静态页面，不连接后端或修改数据库。"""
import functools
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS",
                      "--disable-gpu --disable-background-timer-throttling --disable-renderer-backgrounding")

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineWidgets import QWebEngineView

ROOT = Path(__file__).resolve().parents[1]
CHECKS = r"""
(async () => {
 window.uiProgress="cover";
 const check=(condition,message)=>{if(!condition)throw new Error(message);};
 const pause=()=>new Promise(resolve=>setTimeout(resolve,30));
 check(document.querySelector(".story-copy h1").textContent==="天需慢慢聊，心急则灵散","封面标题");
 check(document.querySelector(".wordmark").textContent.includes("奶聊"),"品牌名");
 check(document.querySelector(".story-copy .eyebrow").textContent==="奶聊·奶蛙陪你聊","品牌副标题");
 check(document.querySelector(".story-copy p").textContent.endsWith("每个小小的想法，都有人和蛙接住"),"封面说明");
 check(document.querySelector(".login-foot").textContent==="奶蛙聊天，轻松相连","底部标语");
 const portrait=document.querySelector(".brand-icon img");
 window.uiProgress="portrait decode";
 await portrait.decode();
 check(portrait.naturalWidth>0,"卡通头像");
 $("register-tab").click();$("login-tab").click();
 check($("login-description").textContent==="和奶蛙继续畅聊","切换登录副标题");
 check($("login-submit").textContent==="登录奶聊","切换登录按钮");
 $("endpoint").value="http://invalid/";
 window.uiProgress="login failure";
 await $("login-form").onsubmit({preventDefault(){}});
 check($("login-submit").textContent==="登录奶聊"&&$("login-error").textContent,"登录失败按钮");
 resetSession();state.user={user_id:1,username:"Bob",role:"owner"};state.connected=true;
 $("login").hidden=true;$("app").hidden=false;
 renderConversations();renderHeader();renderMessages();updateComposer();
 const timer=setInterval(updateComposer,1000);
 const dialog=$("dialog"),nativeShow=dialog.showModal.bind(dialog);
 let opens=0;
 dialog.showModal=()=>{
   check($("dialog-content").childElementCount>0,"弹窗必须先填内容再打开");
   nativeShow();opens++;
 };
 const close=async()=>{dialog.close();await pause();check(state.previewId===null,"关闭后清理预览");};
 async function stable(label) {
   const rect=()=>JSON.stringify([dialog.offsetWidth,dialog.offsetHeight,
     Math.round(dialog.getBoundingClientRect().top),Math.round(dialog.getBoundingClientRect().left)]);
   const before=rect(),until=performance.now()+1200;
   while(performance.now()<until){
     await pause();
     check(dialog.open&&rect()===before,label+"弹窗位置或大小变化");
   }
 }
 try {
   for(let repeat=0;repeat<3;repeat++){
     window.uiProgress="logout "+repeat;
     $("logout").click();await stable("退出登录");await close();
     check(state.user.username==="Bob"&&!$("app").hidden,"取消退出保留会话");
     window.uiProgress="private chat "+repeat;$("new-chat").click();
     check(document.activeElement===$("dialog-content").querySelector("input"),"私聊输入框焦点");
     await stable("发起私聊");await close();
   }
   for(const [pose,name] of [["wave","来啦"],["portrait","蛙？"],["thinking","让我想想"]]){
     window.uiProgress="sticker "+pose;
     previewImage({message_id:42,body:`奶蛙-${name}`},naiwaAssets[pose]);
     const img=$("dialog-content").querySelector("img");
     const height=dialog.offsetHeight;await img.decode();
     check(height===dialog.offsetHeight,"表情解码不改变窗口高度");
     await stable("奶蛙表情");
     await close();check(!dialog.open,"关闭表情预览");
   }
   const response=await fetch(naiwaAssets.thinking);
   await chooseImage(new File([await response.blob()],"奶蛙.png",{type:"image/png"}));
   check($("dialog-title").textContent==="发送图片","表情发送预览");
   await stable("发送预览");
   [...$("dialog-content").querySelectorAll("button")].find(b=>b.textContent==="取消").click();
   await pause();check(!dialog.open,"取消表情发送");
   previewImage({message_id:42,body:"奶蛙"},naiwaAssets.portrait);
   check(state.previewId===42,"预览消息编号");
   await stable("图片查看");await close();
   messageMenu({message_id:1,sender_id:1,sender:"Bob",timestamp:new Date().toISOString(),body:"测试",content_type:"text"});
   check($("dialog-content").textContent.includes("撤回消息"),"消息操作");await close();
   moderate("Alice");check($("dialog-content").querySelector("select").options.length===4,"管理操作");await close();
   $("new-chat").click();
   window.escapeReady=true;
   window.uiResult={ok:true,opens};
 } finally {clearInterval(timer);}
})().catch(error=>{window.uiResult={ok:false,error:error.stack};});
"""


def main():
    app = QApplication(sys.argv[:1])
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(ROOT / "web"))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        view = QWebEngineView()
        view.resize(1320, 860)
        view.show()
        status = {"code": 1, "checking_escape": False}

        def escape_result(ok):
            if ok:
                print("PASS cover copy, login modes, populated modals, focus, three stickers, "
                      "stable geometry across timer ticks, cancel and Escape", flush=True)
                status["code"] = 0
            else:
                print("FAIL Escape did not close the modal", flush=True)
            app.quit()

        def result(value):
            if not value or status["checking_escape"]:
                return
            value = json.loads(value)
            if not value:
                return
            if not value.get("ok"):
                print(value.get("error"), flush=True)
                app.quit()
                return
            status["checking_escape"] = True
            QTest.keyClick(view.focusProxy(), Qt.Key_Escape)
            QTimer.singleShot(100, lambda: view.page().runJavaScript(
                '!document.getElementById("dialog").open', escape_result))

        def loaded(ok):
            print(f"Page loaded: {ok}", flush=True)
            if not ok:
                app.quit()
                return
            view.page().runJavaScript(CHECKS)

        view.loadFinished.connect(loaded)
        view.setUrl(QUrl(f"http://127.0.0.1:{server.server_port}/"))
        poll = QTimer()
        poll.timeout.connect(lambda: view.page().runJavaScript(
            "JSON.stringify(window.uiResult || null)", result))
        poll.start(100)
        def timeout():
            print("FAIL UI test timed out", flush=True)
            view.page().runJavaScript("window.uiProgress || document.readyState",
                                     lambda value: (print(value, flush=True), app.quit()))

        QTimer.singleShot(90000, timeout)
        try:
            app.exec()
        finally:
            view.close()
            server.shutdown()
        return status["code"]


if __name__ == "__main__":
    sys.exit(main())
