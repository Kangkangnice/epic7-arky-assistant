package dev.arky

import android.app.Activity
import android.content.*
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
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
    @Volatile private var screen: Display? = null
    @Volatile private var current: Run? = null
    @Volatile private var checkedWindow = ""
    @Volatile private var opening = false
    private var busy = false
    private var closing = false
    private val supportedPages = android.system.Os.sysconf(android.system.OsConstants._SC_PAGESIZE) == 4096L
    @Volatile private var reader: ImageReader? = null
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
        val panel = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setOnApplyWindowInsetsListener { view, insets ->
                val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                insets
            }
        }
        fun button(text: String, action: () -> Unit) {
            panel.addView(Button(this).apply {
                this.text = text
                filterTouchesWhenObscured = true
                setOnClickListener { runCatching(action).onFailure { event("操作失败 " + it.javaClass.simpleName) } }
            })
        }
        if (!supportedPages) {
            setContentView(TextView(this).apply { text = "当前图像库仅验证 4 KB 内存页，禁止运行" })
            return
        }
        button("1 连接 Shizuku 并授权") { connect() }
        button("2 打开国服独立屏（请先在游戏内登录）") { openGame() }
        button("人工模式 · 仅本人点预览处理登录或返回，完成后点停止") { launch(false, true) }
        button("3 只读检查大厅") { launch(false) }
        button("4 开始无消耗导航") { launch(true) }
        button("停止") { stop("用户停止") }
        button("关闭独立屏") { closeScreen() }
        preview = ImageView(this).apply {
            scaleType = ImageView.ScaleType.FIT_CENTER
            setOnTouchListener { view, touch ->
                val job = current
                if (job?.manual != true || touch.flags and
                    (MotionEvent.FLAG_WINDOW_IS_OBSCURED or MotionEvent.FLAG_WINDOW_IS_PARTIALLY_OBSCURED) != 0)
                    return@setOnTouchListener false
                if (touch.action == MotionEvent.ACTION_UP) {
                    val scale = minOf(view.width / 1920f, view.height / 1080f)
                    val x = (touch.x - (view.width - scale * 1920) / 2) / scale
                    val y = (touch.y - (view.height - scale * 1080) / 2) / scale
                    if (x >= 0 && y >= 0 && x < 1920 && y < 1080)
                        job.touch.offer(Triple(job.shown, x.toInt(), y.toInt()))
                }
                true
            }
        }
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
        worker.execute {
            runCatching {
                if (!Python.isStarted()) Python.start(AndroidPlatform(applicationContext))
                Python.getInstance().getModule("phone").callAttr("probe")
            }.onSuccess { event(it.toString()) }.onFailure { event("Python 或图像库初始化失败") }
        }
    }

    override fun onServiceDisconnected(name: ComponentName) = disconnect()

    private fun disconnect() {
        service = null
        stop("授权服务已断开，远端状态未确认")
        screen = null
        reader?.close()
        reader = null
    }

    private fun stop(reason: String) {
        opening = false
        current = null
        checkedWindow = ""
        if (::log.isInitialized) event(if (busy) "$reason · 正在停止" else "$reason · 当前空闲")
    }

    private fun closeScreen() {
        stop("请求关闭独立屏")
        val remote = service
        val old = reader
        screen = null
        reader = null
        if (::preview.isInitialized) preview.setImageDrawable(null)
        closing = true
        worker.execute {
            val released = runCatching { remote?.closeScreen() }.isSuccess
            old?.close()
            runOnUiThread {
                closing = false
                if (::log.isInitialized) event(if (released) "独立屏已关闭" else "独立屏释放未确认")
            }
        }
    }

    private fun openGame() {
        if (busy || closing || !authorized()) return event("请先授权并等待空闲")
        val remote = service ?: return event("请连接服务")
        val component = packageManager.getLaunchIntentForPackage(GAME)?.component
            ?: return event("未找到国服官方包")
        if (screen != null) return event("独立屏已存在")
        val frames = ImageReader.newInstance(1920, 1080, PixelFormat.RGBA_8888, 3)
        reader = frames
        opening = true
        busy = true
        event("正在由授权服务创建独立屏并核对国服窗口")
        val consent = object : IConsent.Stub() {
            override fun active() = opening && reader === frames && remote === service && authorized()
        }
        worker.execute {
            val result = runCatching {
                val id = remote.open(frames.surface, component.flattenToString(), consent)
                check(id > 0 && consent.active())
                checkNotNull(getSystemService(DisplayManager::class.java).getDisplay(id))
            }
            runOnUiThread {
                busy = false
                if (reader === frames) {
                    screen = if (opening) result.getOrNull() else null
                    opening = false
                    if (screen == null) {
                        event("建屏、启动或窗口核对失败 · " + result.exceptionOrNull()?.javaClass?.simpleName)
                        closeScreen()
                    } else event("已核对国服窗口 · 屏 ${screen?.displayId} · 请只读检查首帧")
                }
            }
        }
    }

    private fun launch(start: Boolean, manual: Boolean = false) {
        if (busy || closing) return event("上一任务尚未退出")
        val target = screen ?: return event("请先打开独立屏")
        val remote = service ?: return event("请先授权")
        if ((manual || start) && Build.VERSION.SDK_INT < 33) return event("系统不支持应用定向输入，仅能只读")
        if (start && checkedWindow.isEmpty()) return event("请先只读检查大厅")
        val job = Run(target, remote, reader!!, if (start) checkedWindow else "", manual)
        checkedWindow = ""
        current = job
        busy = true
        worker.execute {
            val result = runCatching {
                job.task = remote.begin(target.displayId, object : IConsent.Stub() {
                    override fun active() = !job.stopped()
                })
                if (manual) job.interact() else {
                    if (!Python.isStarted()) Python.start(AndroidPlatform(applicationContext))
                    Python.getInstance().getModule("phone").callAttr("run", job, start)
                }
                check(!job.stopped())
            }
            val ended = runCatching { if (job.task != 0L) remote.end(job.task) }.isSuccess
            runOnUiThread {
                busy = false
                if (!ended || remote !== service || job.unconfirmed) {
                    current = null
                    event("服务或输入收尾未确认，需关闭独立屏")
                    closeScreen()
                } else if (current !== job) event("已停止，需重新检查")
                else {
                    current = null
                    if (result.isSuccess) {
                        if (!start && !manual) checkedWindow = job.owner
                        event(if (start) "已确认回到大厅" else "只读检查通过，请核对预览")
                    } else event("已中止 · " + job.reason)
                }
            }
        }
    }

    inner class Run(val target: Display, val remote: IGame, val frames: ImageReader,
                    var owner: String, val manual: Boolean) {
        var unconfirmed = false
        var task = 0L
        val touch = java.util.concurrent.ArrayBlockingQueue<Triple<Long, Int, Int>>(1)
        @Volatile var shown = 0L

        fun interact() {
            event("android 人工模式，自动导航已禁用")
            while (!stopped()) {
                val pixels = frame()
                check(Python.getInstance().getModule("phone").callAttr("valid", pixels).toBoolean())
                val request = touch.poll(450, java.util.concurrent.TimeUnit.MILLISECONDS) ?: continue
                check(request.first == stamp)
                tap(request.second, request.third)
                touch.clear()
            }
        }

        private val id = target.displayId
        private var stamp = 0L
        private var captured = 0L
        var reason = "Python 或图像库加载失败"

        fun stopped(): Boolean {
            if (current !== this || screen !== target || service !== remote ||
                !authorized() || !target.isValid || id <= 0) return true
            val metrics = DisplayMetrics()
            target.getRealMetrics(metrics)
            return metrics.widthPixels != 1920 || metrics.heightPixels != 1080 ||
                metrics.densityDpi != 280 || target.rotation != Surface.ROTATION_0
        }

        fun event(message: String) {
            if (message.contains("android") || message.contains("转场确认") ||
                message.contains("点击验收")) this@MainActivity.event(message)
        }

        fun frame(): ByteArray {
            reason = "授权、屏幕或窗口失效"
            check(!stopped())
            val focus = remote.focus(task)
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
                    check(it.timestamp > 0L)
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
                    val capturedStamp = stamp
                    runOnUiThread {
                        if (current === this) {
                            preview.setImageBitmap(small)
                            shown = capturedStamp
                        }
                    }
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
            unconfirmed = true
            val accepted = remote.tap(task, stamp, owner, x, y, captured)
            unconfirmed = false
            check(accepted)
            event("android 屏 $id 帧 $stamp 输入已确认")
        }
    }

    override fun onDestroy() {
        closeScreen()
        worker.execute {
            if (service != null) runCatching { Shizuku.unbindUserService(args, this, true) }
        }
        worker.shutdown()
        Shizuku.removeBinderDeadListener(dead)
        Shizuku.removeRequestPermissionResultListener(permission)
        super.onDestroy()
    }
}
