package dev.arky

import android.app.Activity
import android.app.ActivityOptions
import android.content.*
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.os.*
import android.util.DisplayMetrics
import android.view.*
import android.widget.*
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import rikka.shizuku.Shizuku
import java.nio.ByteBuffer
import java.util.concurrent.Executors

class MainActivity : Activity(), ServiceConnection {
    private val worker = Executors.newSingleThreadExecutor()
    private lateinit var log: TextView
    private lateinit var preview: ImageView
    private lateinit var args: Shizuku.UserServiceArgs
    @Volatile private var service: IGame? = null
    @Volatile private var screen: VirtualDisplay? = null
    @Volatile private var current: Run? = null
    @Volatile private var checkedWindow = ""
    private var busy = false
    private var reader: ImageReader? = null
    private val dead = Shizuku.OnBinderDeadListener {
        runOnUiThread { disconnect() }
    }
    private val permission = Shizuku.OnRequestPermissionResultListener { _, result ->
        if (result == PackageManager.PERMISSION_GRANTED) connect() else event("未授权，禁止输入")
    }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE or WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        args = Shizuku.UserServiceArgs(ComponentName(this, GameService::class.java))
            .daemon(false).processNameSuffix("game")
        Shizuku.addBinderDeadListener(dead)
        Shizuku.addRequestPermissionResultListener(permission)
        val panel = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        fun button(text: String, action: () -> Unit) {
            panel.addView(Button(this).apply {
                this.text = text
                setOnClickListener { runCatching(action).onFailure { event("操作失败 " + it.javaClass.simpleName) } }
            })
        }
        button("1 连接 Shizuku 并授权") { connect() }
        button("2 打开国服独立屏（请先在游戏内登录）") { openGame() }
        button("3 只读检查大厅") { launch(false) }
        button("4 开始无消耗导航") { launch(true) }
        button("停止") { stop("已停止，需手动重新检查") }
        button("关闭独立屏") { closeScreen() }
        preview = ImageView(this)
        panel.addView(preview, -1, 0)
        (preview.layoutParams as LinearLayout.LayoutParams).weight = 1f
        log = TextView(this).apply { setTextIsSelectable(false) }
        val scroll = ScrollView(this).apply { addView(log) }
        panel.addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f))
        setContentView(panel)
        event("亚卡助手 Dev · 未连接 · 仅支持国服官方包")
    }

    private fun event(message: String) = runOnUiThread {
        log.append(message + "\n")
        (log.parent as ScrollView).post { (log.parent as ScrollView).fullScroll(View.FOCUS_DOWN) }
    }

    private fun authorized() = Shizuku.pingBinder() &&
        Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED &&
        moe.shizuku.server.IShizukuService.Stub.asInterface(Shizuku.getBinder()).checkSelfPermission()

    private fun connect() {
        when {
            !Shizuku.pingBinder() -> event("请先在手机启动 Shizuku")
            !authorized() -> Shizuku.requestPermission(1)
            service == null -> Shizuku.bindUserService(args, this)
            else -> event("已连接")
        }
    }

    override fun onServiceConnected(name: ComponentName, binder: IBinder) {
        service = IGame.Stub.asInterface(binder)
        event("已授权，设备服务已连接")
    }

    override fun onServiceDisconnected(name: ComponentName) = disconnect()

    private fun disconnect() {
        service = null
        stop("授权服务已断开")
    }

    private fun stop(reason: String) {
        current = null
        checkedWindow = ""
        event(reason)
    }

    private fun closeScreen() {
        stop("独立屏已关闭")
        screen?.release()
        screen = null
        reader?.close()
        reader = null
        preview.setImageDrawable(null)
    }

    private fun openGame() {
        if (busy || !authorized() || service == null) return event("请先授权并等待空闲")
        val intent = packageManager.getLaunchIntentForPackage(GAME) ?: return event("未找到国服官方包")
        if (screen != null) return event("独立屏已存在")
        val frames = ImageReader.newInstance(1920, 1080, PixelFormat.RGBA_8888, 3)
        reader = frames
        try {
            val target = getSystemService(DisplayManager::class.java).createVirtualDisplay(
                "Arky Dev", 1920, 1080, 280, frames.surface,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_PUBLIC or DisplayManager.VIRTUAL_DISPLAY_FLAG_OWN_CONTENT_ONLY)
            screen = target
            val id = target.display.displayId
            check(id > 0)
            startActivity(intent, ActivityOptions.makeBasic().setLaunchDisplayId(id).toBundle())
            event("已请求启动游戏，目标屏 $id · 等大厅加载后只读检查")
        } catch (e: Exception) {
            closeScreen()
            throw e
        }
    }

    private fun launch(start: Boolean) {
        if (busy) return event("上一任务尚未退出")
        val target = screen ?: return event("请先打开独立屏")
        val remote = service ?: return event("请先授权")
        if (start && checkedWindow.isEmpty()) return event("请先只读检查大厅")
        val job = Run(target, remote, reader!!, if (start) checkedWindow else "")
        checkedWindow = ""
        current = job
        busy = true
        worker.execute {
            val result = runCatching {
                if (!Python.isStarted()) Python.start(AndroidPlatform(applicationContext))
                Python.getInstance().getModule("phone").callAttr("run", job, start)
                check(!job.stopped())
            }
            runOnUiThread {
                busy = false
                if (current === job) {
                    current = null
                    if (result.isSuccess) {
                        if (!start) checkedWindow = job.owner
                        event(if (start) "已确认回到大厅" else "只读检查通过，请核对预览")
                    } else event("已中止 · " + job.reason)
                }
            }
        }
    }

    inner class Run(val target: VirtualDisplay, val remote: IGame, val frames: ImageReader,
                    var owner: String) {
        private val id = target.display.displayId
        private var stamp = 0L
        private var captured = 0L
        var reason = "Python 或图像库加载失败"

        fun stopped(): Boolean {
            if (current !== this || screen !== target || service !== remote ||
                !authorized() || !target.display.isValid || id <= 0) return true
            val metrics = DisplayMetrics()
            target.display.getRealMetrics(metrics)
            return metrics.widthPixels != 1920 || metrics.heightPixels != 1080 ||
                metrics.densityDpi != 280 || target.display.rotation != Surface.ROTATION_0
        }

        fun event(message: String) {
            if (message.contains("android") || message.contains("转场确认") ||
                message.contains("点击验收")) this@MainActivity.event(message)
        }

        fun frame(): ByteArray {
            reason = "授权、屏幕或窗口失效"
            check(!stopped())
            val focus = remote.focus(id)
            if (owner.isEmpty()) owner = focus
            check(focus.isNotEmpty() && focus == owner)
            reason = "没有新的标准游戏帧"
            frames.acquireLatestImage()?.close()
            captured = SystemClock.elapsedRealtime()
            while (!stopped() && SystemClock.elapsedRealtime() - captured < 1200) {
                val image = frames.acquireLatestImage()
                if (image == null) {
                    Thread.sleep(15)
                    continue
                }
                image.use {
                    check(it.timestamp > stamp && it.width == 1920 && it.height == 1080)
                    stamp = it.timestamp
                    val plane = it.planes.single()
                    check(plane.pixelStride == 4)
                    val pixels = ByteArray(1920 * 1080 * 4)
                    for (y in 0 until 1080) {
                        plane.buffer.position(y * plane.rowStride)
                        plane.buffer.get(pixels, y * 7680, 7680)
                    }
                    val bitmap = Bitmap.createBitmap(1920, 1080, Bitmap.Config.ARGB_8888)
                    bitmap.copyPixelsFromBuffer(ByteBuffer.wrap(pixels))
                    val small = Bitmap.createScaledBitmap(bitmap, 480, 270, true)
                    bitmap.recycle()
                    runOnUiThread { if (screen === target) preview.setImageBitmap(small) }
                    reason = "页面、控件或落点未确认"
                    event("android 屏 $id 1920×1080 280dpi 帧 $stamp")
                    return pixels
                }
            }
            error("frame")
        }

        fun tap(x: Int, y: Int) {
            reason = "派发检查失败或输入未确认"
            check(!stopped())
            val consent = object : IConsent.Stub() {
                override fun active() = !stopped() && SystemClock.elapsedRealtime() - captured in 0L..1800L
            }
            check(remote.tap(id, owner, x, y, captured, consent))
        }
    }

    override fun onDestroy() {
        closeScreen()
        worker.shutdownNow()
        Shizuku.removeBinderDeadListener(dead)
        Shizuku.removeRequestPermissionResultListener(permission)
        if (service != null) runCatching { Shizuku.unbindUserService(args, this, true) }
        super.onDestroy()
    }
}
