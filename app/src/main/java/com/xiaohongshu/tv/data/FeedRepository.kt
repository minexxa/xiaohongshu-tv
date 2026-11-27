package com.xiaohongshu.tv.data

import com.xiaohongshu.tv.data.history.WatchHistory
import com.xiaohongshu.tv.data.FeedApi.FeedItem
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.withContext

/**
 * 视频流数据仓库（小红书 SSR）。
 *
 * 数据链路（两步）：
 *  1. getFeedItems() 拉推荐卡片（含图文 + 视频），过滤出 type=video
 *  2. getVideo(item) 逐条取详情里的 masterUrl 直链（video/mp4）
 *
 * 职责：
 *  - 按 id 去重累积，维护沉浸流列表
 *  - 影视横屏优先（可开关）：端上多轮拉候选 + tvScore 加权排序
 *  - 历史/收藏回源：用本地缓存的 playUrl 构造 VideoInfo
 */
class FeedRepository(private val api: FeedApi = FeedApi()) {

    private val videos = mutableListOf<VideoInfo>()
    private val seenIds = mutableSetOf<String>()
    private var isLoading = false

    /** 影视横屏优先模式（TV 大屏优化） */
    var landscapeOnly: Boolean = false

    fun currentList(): List<VideoInfo> = videos.toList()
    fun isLoading(): Boolean = isLoading

    /**
     * 加载更多视频。
     * 拉一批 feed 卡片 → 过滤视频 → 并发取直链 → 去重入库。
     * @return 本次新增的视频数量
     */
    suspend fun loadMore(targetCount: Int = 5): Result<Int> = withContext(Dispatchers.IO) {
        if (isLoading) return@withContext Result.success(0)
        isLoading = true
        var lastError: Throwable? = null
        try {
            // 1. 拉 feed 卡片（SSR 偶发空 feed，重试 3 次）
            var items: List<FeedItem>? = null
            repeat(3) { attempt ->
                val r = api.getFeedItems()
                val got = r.getOrNull()
                if (!got.isNullOrEmpty()) {
                    items = got
                    return@repeat
                }
                lastError = r.exceptionOrNull() ?: Exception("feed 返回空")
                if (attempt < 2) delay(500)
            }
            if (items == null) {
                return@withContext Result.failure(lastError ?: Exception("feed 拉取失败"))
            }

            // 2. 过滤：只视频 + 未见过；横屏模式下多取一些候选
            val needCount = if (landscapeOnly) targetCount * 4 else targetCount * 2
            val candidates = items.filter { it.isVideo && it.id !in seenIds }
                .take(needCount.coerceAtMost(16))
            if (candidates.isEmpty()) {
                return@withContext Result.success(0)
            }

            // 3. 并发取直链（每条一个详情页请求），保留失败原因便于排查
            val detailResults = candidates.map { item ->
                async(Dispatchers.IO) { api.getVideo(item) }
            }.awaitAll()
            val resolved = detailResults.mapNotNull { it.getOrNull() }
                .filter { !it.playUrl.isNullOrBlank() }

            if (resolved.isEmpty() && candidates.isNotEmpty()) {
                val firstErr = detailResults.firstOrNull { it.isFailure }?.exceptionOrNull()
                lastError = firstErr
                return@withContext Result.failure(
                    firstErr ?: Exception("直链解析失败(${candidates.size}条)")
                )
            }

            // 4. 排序（横屏模式按 tvScore）+ 去重入库
            val ordered = if (landscapeOnly) {
                resolved.sortedWith(
                    compareByDescending<VideoInfo> { it.tvScore() }
                        .thenBy { kotlin.random.Random.nextInt() }
                )
            } else resolved

            var added = 0
            for (video in ordered) {
                if (added >= targetCount) break
                if (video.awemeId.isBlank() || !seenIds.add(video.awemeId)) continue
                videos.add(video)
                added++
            }
            Result.success(added)
        } finally {
            isLoading = false
        }
    }

    /** 首次加载：清空后拉一批 */
    suspend fun loadInitial(): Result<Int> = withContext(Dispatchers.IO) {
        videos.clear()
        seenIds.clear()
        loadMore(8)
    }

    fun findById(id: String): VideoInfo? = videos.firstOrNull { it.awemeId == id }

    /** 从本地观看历史缓存构造 VideoInfo（历史/收藏页播放用） */
    fun resolveFromCache(history: WatchHistory): VideoInfo = VideoInfo(
        awemeId = history.awemeId,
        title = history.title,
        author = history.author,
        durationMs = history.durationMs,
        cover = history.cover,
        playUrl = history.playUrl,
        source = "local_cache",
    )

    /** 按 ID 从网络解析（历史/收藏回源：裸 ID 取详情 SSR） */
    suspend fun resolveById(id: String): Result<VideoInfo> = api.resolveVideo(id)

    /** 把指定视频放到流首位（已存在则不动，避免重复） */
    fun prepend(video: VideoInfo) {
        if (seenIds.contains(video.awemeId)) {
            val idx = videos.indexOfFirst { it.awemeId == video.awemeId }
            if (idx > 0) {
                val item = videos.removeAt(idx)
                videos.add(0, item)
            }
        } else {
            seenIds.add(video.awemeId)
            videos.add(0, video)
        }
    }
}
