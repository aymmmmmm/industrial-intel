# 云端公开阅读副本

128 保留采编、发布和账户数据。腾讯云通过现有 SSH 回环隧道每分钟请求一次 `/internal/reader-snapshot`。128 在 PostgreSQL 只读事务中核对已发布的版本、来源和汇总，返回核对时刻和压缩文件的 SHA-256。内容未变时返回 304。文件更新时，云端完成校验和解压检查后才切换当前版本。公网请求内部导出地址会得到 404。

| 请求 | 云端行为 |
| --- | --- |
| 游客看文章列表、专题、阅读概览或精简日报和周报目录 | 读取最近成功同步的公开目录。 |
| 游客打开文章或汇总 | 保存最近 64 篇文章正文及日报、周报各 20 期正文。目录尚未收录的新链接和更早的正文直接查 128。 |
| 游客看图 | 只复制项目既有的、带许可与署名的内嵌图片以及原图出处二维码。第三方图片链接保留原地址。每次同步最多复制 16 MiB 图片。缺图时正常请求 128。 |
| 携带会话、授权或防伪标记的请求，收藏、历史、关注、通知和写操作 | 通过既有接口访问 128。 |
| 副本失效或尚未就绪 | 公网入口自动请求 128。如果 128 同时不可用，请求失败。 |

文章搜索在所有正文都在副本内时使用公开内容及专题别名搜索，否则查 128。副本响应头 `X-Intel-Serving: cloud-replica` 标识实际读取路径，`X-Intel-Snapshot-At` 是 128 核对数据时的 Unix 时间戳。显示的文章发布日期和日报期次来自原始内容。响应使用 `Cache-Control: no-store`。手机应用自行保留的已读页面按客户端刷新规则更新。

撤回文章后，下一次成功同步会同时移除其正文、图片和依赖它的公开汇总。健康链路每分钟启动一次刷新，切换还需加上生成和传输耗时。链路中断时，从上一次源端核对起满 15 分钟即停止使用旧内容。源端的已撤回详情返回 404。超时或同步失败时，副本保留上次核对时刻。

## 安装和回退

把本目录中的 `reader_replica.py`、`install-reader.sh`、三个 `industrial-intel-reader*` 单元及 `nginx-public.conf`，与 `backend/app/reader_search.py` 一起复制到云网关的 `/opt/industrial-intel/reader-deploy/`。搜索文件与副本服务在同一目录交付。在云主机执行以下命令。

```sh
cd /opt/industrial-intel/reader-deploy
sudo sh install-reader.sh stage
sudo sh install-reader.sh activate
systemctl status industrial-intel-reader.service industrial-intel-reader-refresh.timer
journalctl -u industrial-intel-reader-refresh.service -n 10
curl -fsS -D - -o /dev/null 'https://api.msg4anym.cn/api/digests?kind=daily&compact=true&limit=1'
```

激活会先验证真实内容可以读取，再备份正在使用的 Nginx 配置、检查新配置并重载。回退时在同一目录执行 `sudo sh install-reader.sh rollback`，恢复网关原配置并停用刷新和读取服务。
