"""定时 Workflow 监控告警邮件模板。

告警发送与邮件预览共用同一渲染函数，保证看到的样式和真实邮件一致。
"""
from __future__ import annotations

import html as html_lib
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

TYPE_LABELS = {"failure": "执行失败", "missing": "定时未触发", "stuck": "执行卡住"}
TYPE_COLORS = {
    "failure": ("#b42318", "#fef3f2", "#fecdca"),
    "missing": ("#a61e4d", "#fdf2f8", "#fbcfe8"),
    "stuck": ("#b54708", "#fff6ed", "#fed7aa"),
}


def _esc(value: Any) -> str:
    return html_lib.escape(str(value if value is not None else ""), quote=True)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return _as_utc(value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return _as_utc(datetime.fromisoformat(value.strip().replace("Z", "+00:00")))
    except ValueError:
        return None


def _tz(tz_name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name or "Asia/Shanghai")
    except Exception:  # noqa: BLE001
        return ZoneInfo("Asia/Shanghai")


def _fmt_dt(value: datetime | None, tz_name: str | None) -> str:
    dt = _as_utc(value)
    if dt is None:
        return "-"
    return dt.astimezone(_tz(tz_name)).strftime("%Y-%m-%d %H:%M")


def _summary_pills(summary: dict[str, Any]) -> str:
    def val(key: str) -> int:
        try:
            return int(summary.get(key) or 0)
        except (TypeError, ValueError):
            return 0

    values = (
        ("总 Job", val("total"), "#475467", "#f2f4f7"),
        ("成功", val("success"), "#067647", "#ecfdf3"),
        ("失败", val("failure"), "#b42318", "#fef3f2"),
        ("跳过", val("skipped"), "#667085", "#f9fafb"),
        ("其他", val("other"), "#b54708", "#fff6ed"),
    )
    return "".join(
        f'<span style="display:inline-block;margin:0 6px 6px 0;padding:3px 9px;'
        f'border-radius:999px;background:{bg};color:{color};font-size:12px;'
        f'font-weight:600;white-space:nowrap;">{label} {count}</span>'
        for label, count, color, bg in values
    )


def _button(url: str, label: str, *, primary: bool = False) -> str:
    if not url:
        return ""
    bg = "#1d4ed8" if primary else "#ffffff"
    color = "#ffffff" if primary else "#1d4ed8"
    border = "#1d4ed8" if primary else "#bfdbfe"
    return (
        f'<a href="{_esc(url)}" target="_blank" rel="noopener" '
        f'style="display:inline-block;margin:0 8px 8px 0;padding:9px 14px;'
        f'border-radius:6px;background:{bg};color:{color};border:1px solid {border};'
        f'font-size:13px;font-weight:600;text-decoration:none;white-space:nowrap;">'
        f"{_esc(label)}</a>"
    )


def _metric(label: str, value: int, color: str, bg: str, border: str) -> str:
    return (
        '<td width="25%" valign="top" style="padding:0 4px;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'border="0" style="width:100%;border-collapse:separate;border:1px solid {border};'
        f'border-radius:10px;background:{bg};">'
        '<tr><td align="center" style="padding:14px 8px 12px;">'
        f'<div style="font-size:26px;font-weight:700;line-height:1.15;color:{color};">{value}</div>'
        f'<div style="padding-top:5px;font-size:12px;color:#475467;white-space:nowrap;">{label}</div>'
        "</td></tr></table></td>"
    )


def _alert_card(
    item: dict[str, Any],
    *,
    target: Any,
    wf: Any,
    window_label: str,
    workflow_url: str,
    actions_url: str,
) -> str:
    alert = item["alert"]
    run = item.get("run")
    summary = item.get("summary") or {}
    failed_jobs = item.get("failed_jobs") or []
    details = getattr(alert, "details", None) or {}
    alert_type = alert.alert_type
    label = TYPE_LABELS.get(alert_type, alert_type)
    color, bg, border = TYPE_COLORS.get(alert_type, ("#475467", "#f8fafc", "#e4e7ec"))
    tz_name = getattr(target, "timezone", None) or "Asia/Shanghai"

    started = item.get("started_at") or item.get("sort_dt")
    started_text = _fmt_dt(started, tz_name)
    time_label = {
        "failure": "启动时间",
        "stuck": "启动时间",
        "missing": "期望触发",
    }.get(alert_type, "发生时间")
    run_id = (getattr(run, "github_run_id", None) if run is not None else None) or getattr(
        alert, "github_run_id", None
    )
    branch = getattr(alert, "branch", None) or (
        getattr(run, "branch", None) if run is not None else None
    )
    event = getattr(alert, "event", None) or (
        getattr(run, "event", None) if run is not None else None
    )
    run_status = details.get("status") or (
        getattr(run, "status", None) if run is not None else None
    )
    commit_sha = details.get("commit_sha") or (
        getattr(run, "commit_sha", None) if run is not None else None
    )
    run_attempt = details.get("run_attempt") or (
        getattr(run, "run_attempt", None) if run is not None else None
    )
    owner = getattr(wf, "repo_owner", "") or ""
    repo = getattr(wf, "repo_name", "") or ""
    repo_slug = f"{owner}/{repo}"
    run_url = getattr(alert, "run_url", None) or (
        f"https://github.com/{repo_slug}/actions/runs/{run_id}" if run_id else ""
    )
    commit_url = (
        f"https://github.com/{repo_slug}/commit/{commit_sha}" if commit_sha else ""
    )

    meta_rows: list[str] = []

    def meta_row(name: str, value_html: str) -> None:
        meta_rows.append(
            '<tr>'
            f'<td style="padding:2px 0;font-size:12px;color:#667085;white-space:nowrap;" width="76">{_esc(name)}</td>'
            f'<td style="padding:2px 0;font-size:12px;color:#344054;">{value_html}</td>'
            "</tr>"
        )

    if alert_type == "missing":
        expected = _parse_dt(details.get("expected_fire_at"))
        expected_text = _fmt_dt(expected, tz_name) if expected else started_text
        grace_minutes = details.get("grace_minutes")
        schedule_cron = details.get("schedule_cron") or getattr(target, "schedule_cron", None)
        detail_html = (
            '<div style="margin-top:12px;padding:12px 14px;border:1px solid #fce7f3;'
            'border-radius:8px;background:#fff7fb;">'
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
            '<tr><td style="padding:2px 0;font-size:12px;color:#9d174d;width:88px;white-space:nowrap;">期望触发时间</td>'
            f'<td style="padding:2px 0;font-size:13px;color:#831843;font-weight:700;">{_esc(expected_text)}'
            f' <span style="font-weight:400;color:#ad6588;">（{_esc(tz_name)}）</span></td></tr>'
            '<tr><td style="padding:2px 0;font-size:12px;color:#9d174d;white-space:nowrap;">容忍窗口</td>'
            f'<td style="padding:2px 0;font-size:13px;color:#831843;">'
            f'{_esc(grace_minutes if grace_minutes is not None else getattr(target, "grace_minutes", "-"))} 分钟</td></tr>'
            '<tr><td style="padding:2px 0;font-size:12px;color:#9d174d;white-space:nowrap;">调度计划</td>'
            f'<td style="padding:2px 0;font-size:13px;color:#831843;"><code>{_esc(schedule_cron or "未配置")}</code></td></tr>'
            '<tr><td style="padding:2px 0;font-size:12px;color:#9d174d;white-space:nowrap;">检测结果</td>'
            '<td style="padding:2px 0;font-size:13px;color:#831843;">未发现 <code>event=schedule</code> 的运行记录</td></tr>'
            "</table></div>"
        )
        if item.get("error_text") or getattr(alert, "message", None):
            note = _esc(item.get("error_text") or getattr(alert, "message", None) or "")
            detail_html += (
                '<div style="margin-top:8px;font-size:12px;line-height:1.75;color:#667085;">'
                f"告警说明：{note}</div>"
            )
        action_html = _button(workflow_url, "查看 Workflow 调度页", primary=True) + _button(
            actions_url, "查看 Actions 运行历史"
        )
    elif alert_type == "stuck":
        running = details.get("running_minutes")
        threshold = getattr(target, "stuck_threshold_minutes", None)
        if running is None:
            running = "-"
        if threshold is None:
            threshold = "-"
        text = item.get("error_text") or getattr(alert, "message", None) or ""
        detail_html = (
            '<div style="margin-top:12px;padding:12px 14px;border:1px solid #fde3c8;'
            'border-radius:8px;background:#fffaeb;">'
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
            '<tr><td style="padding:2px 0;font-size:12px;color:#b54708;width:88px;white-space:nowrap;">已运行</td>'
            f'<td style="padding:2px 0;font-size:13px;color:#7a2e0e;font-weight:700;">{_esc(running)} 分钟'
            f' <span style="font-weight:400;color:#b07a4a;">（告警阈值 {_esc(threshold)} 分钟）</span></td></tr>'
            '<tr><td style="padding:2px 0;font-size:12px;color:#b54708;white-space:nowrap;">当前状态</td>'
            f'<td style="padding:2px 0;font-size:13px;color:#7a2e0e;"><code>{_esc(run_status or "-")}</code></td></tr>'
            "</table></div>"
        )
        if text:
            detail_html += (
                '<div style="margin-top:8px;font-size:12px;line-height:1.75;color:#667085;">'
                f"告警说明：{_esc(text)}</div>"
            )
        action_html = _button(run_url, "查看 GitHub Run", primary=True) + _button(
            workflow_url, "查看 Workflow 调度页"
        )
    else:
        failed_job_html = ""
        if failed_jobs:
            job_chunks: list[str] = []
            for job in failed_jobs[:6]:
                job_name = _esc(job.get("name") or "未命名 Job")
                job_status = _esc(str(job.get("status") or "-").lower())
                steps = " → ".join(
                    _esc(step.get("name") or "-")
                    for step in (job.get("failed_steps") or [])
                )
                job_url = job.get("url") or ""
                job_link = (
                    f' <a href="{_esc(job_url)}" target="_blank" rel="noopener" '
                    'style="font-size:12px;color:#1d4ed8;text-decoration:none;">查看 Job 日志 →</a>'
                    if job_url
                    else ""
                )
                job_chunks.append(
                    '<div style="margin-bottom:8px;padding:10px 12px;border:1px solid #fee4e2;'
                    'border-radius:6px;background:#fffbfa;">'
                    '<div style="font-size:13px;font-weight:700;color:#912018;">'
                    f'✕ {job_name}'
                    '<span style="display:inline-block;margin-left:8px;padding:1px 7px;'
                    'border-radius:999px;background:#fee4e2;color:#b42318;font-size:11px;'
                    f'font-weight:600;">{job_status}</span>{job_link}</div>'
                    + (
                        '<div style="margin-top:4px;font-size:12px;line-height:1.6;color:#667085;">'
                        f"失败步骤：{steps}</div>"
                        if steps
                        else ""
                    )
                    + "</div>"
                )
            if len(failed_jobs) > 6:
                job_chunks.append(
                    '<div style="margin-top:4px;font-size:12px;color:#667085;">'
                    f"…其余 {len(failed_jobs) - 6} 个失败 Job，请在 Run 中查看完整列表</div>"
                )
            failed_job_html = (
                '<div style="margin-top:12px;">'
                '<div style="margin-bottom:6px;font-size:12px;font-weight:700;color:#667085;">'
                f"失败 Job（{len(failed_jobs)}）</div>"
                + "".join(job_chunks)
                + "</div>"
            )
        else:
            text = item.get("error_text") or getattr(alert, "message", None) or ""
            failed_job_html = (
                '<div style="margin-top:12px;padding:12px 14px;border:1px solid #fee4e2;'
                'border-radius:8px;background:#fffbfa;font-size:13px;line-height:1.75;color:#475467;">'
                f"{_esc(text)}</div>"
            )
        retry_count = int(details.get("auto_retry_count") or 0)
        retry_html = (
            '<div style="margin-top:10px;padding:7px 10px;border-radius:6px;background:#fffaeb;'
            'border:1px solid #fedf89;color:#93370d;font-size:12px;">'
            f"已自动重试 {retry_count} 次仍失败</div>"
            if retry_count > 0
            else ""
        )
        detail_html = (
            failed_job_html
            + retry_html
            + (
                f'<div style="margin-top:10px;">{_summary_pills(summary)}</div>'
                if summary
                else ""
            )
        )
        action_html = _button(run_url, "查看 GitHub Run", primary=True) + (
            _button(commit_url, "查看提交记录")
            if commit_sha
            else ""
        )

    if alert_type != "missing" and branch:
        meta_row("分支", f'<strong style="color:#344054;">{_esc(branch)}</strong>')
    if alert_type != "missing" and event:
        meta_row("Event", f'<strong style="color:#344054;">{_esc(event)}</strong>')
    if alert_type != "missing" and run_status:
        meta_row("Run 状态", f"<code>{_esc(run_status)}</code>")
    if alert_type != "missing" and commit_sha:
        meta_row(
            "提交",
            (
                f'<a href="{_esc(commit_url)}" target="_blank" rel="noopener" '
                'style="color:#1d4ed8;text-decoration:none;">'
                f"<code>{_esc(str(commit_sha)[:10])}</code></a>"
            ),
        )
    if alert_type != "missing" and run_attempt and int(run_attempt) > 1:
        meta_row("尝试次数", f"第 {int(run_attempt)} 次运行（重跑）")
    meta_html = (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
        + "".join(meta_rows)
        + "</table>"
        if meta_rows
        else ""
    )

    run_label = f"run #{run_id}" if run_id else "未关联 Run"
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'border="0" style="width:100%;border-collapse:separate;margin:0 0 14px;">'
        '<tr><td style="padding:16px 18px;border:1px solid #e4e9f2;border-left:4px solid '
        f'{color};border-radius:10px;background:#ffffff;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
        '<tr><td valign="middle">'
        '<span style="display:inline-block;padding:3px 9px;border-radius:999px;'
        f'border:1px solid {border};background:{bg};color:{color};font-size:12px;font-weight:700;">'
        f"{_esc(label)}</span>"
        '<span style="margin-left:10px;font-size:12px;color:#667085;">'
        f"{_esc(time_label)}</span>"
        f'<span style="margin-left:6px;font-size:15px;font-weight:700;color:#101828;">{_esc(started_text)}</span>'
        "</td>"
        '<td align="right" valign="middle" style="font-size:12px;color:#667085;white-space:nowrap;">'
        f"{_esc(run_label)}</td></tr></table>"
        + (f'<div style="margin-top:10px;">{meta_html}</div>' if meta_html else "")
        + detail_html
        + (
            f'<div style="margin-top:14px;">{action_html}</div>'
            if action_html
            else ""
        )
        + "</td></tr></table>"
    )


def render_alert_email(
    target: Any,
    wf: Any,
    rows_data: list[dict[str, Any]],
    type_counts: dict[str, int],
    aggregate: dict[str, int],
    window_label: str,
) -> str:
    esc = _esc
    owner = getattr(wf, "repo_owner", "") or ""
    repo = getattr(wf, "repo_name", "") or ""
    repo_slug = f"{owner}/{repo}"
    actions_url = f"https://github.com/{repo_slug}/actions"
    workflow_path = (getattr(wf, "workflow_path", "") or "").strip()
    workflow_file = workflow_path.split("/")[-1] if workflow_path else ""
    workflow_url = (
        f"https://github.com/{repo_slug}/actions/workflows/{workflow_file}"
        if workflow_file
        else actions_url
    )
    total = sum(type_counts.values())
    tz_name = getattr(target, "timezone", None) or "Asia/Shanghai"
    now = datetime.now(UTC)

    metrics_html = (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="width:100%;border-collapse:collapse;margin:0 -4px;"><tr>'
        + _metric("异常总数", total, "#101828", "#f8fafc", "#e4e7ec")
        + _metric("执行失败", type_counts.get("failure", 0), "#b42318", "#fef3f2", "#fecdca")
        + _metric("定时未触发", type_counts.get("missing", 0), "#a61e4d", "#fdf2f8", "#fbcfe8")
        + _metric("执行卡住", type_counts.get("stuck", 0), "#b54708", "#fff6ed", "#fed7aa")
        + "</tr></table>"
    )

    def info_row(label: str, value_html: str) -> str:
        return (
            "<tr>"
            f'<td style="padding:4px 0;font-size:12px;color:#667085;width:82px;white-space:nowrap;">{esc(label)}</td>'
            f'<td style="padding:4px 0;font-size:13px;color:#344054;">{value_html}</td>'
            "</tr>"
        )

    schedule_cron = getattr(target, "schedule_cron", None)
    grace_minutes = getattr(target, "grace_minutes", None)
    info_rows = [
        info_row(
            "仓库",
            f'<strong style="color:#101828;">{esc(owner)}/{esc(repo)}</strong>',
        ),
        info_row(
            "Workflow",
            f'<a href="{esc(workflow_url)}" target="_blank" rel="noopener" '
            f'style="color:#1d4ed8;text-decoration:none;font-weight:600;">{esc(getattr(wf, "workflow_name", "") or "-")}</a>',
        ),
        info_row("统计区间", f'<strong style="color:#101828;">{esc(window_label)}</strong>'),
    ]
    if schedule_cron:
        info_rows.append(info_row("调度计划", f"<code>{esc(schedule_cron)}</code>"))
    if grace_minutes is not None:
        info_rows.append(info_row("容忍窗口", f"{esc(grace_minutes)} 分钟"))
    info_rows.append(info_row("时区", esc(tz_name)))
    info_html = (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="width:100%;border-collapse:collapse;border:1px solid #e8edf5;border-radius:10px;'
        'background:#f8fafc;"><tr><td style="padding:12px 16px;">'
        + "".join(info_rows)
        + "</td></tr></table>"
    )

    aggregate_values = {
        key: int(aggregate.get(key) or 0) for key in aggregate
    } if aggregate else {}
    aggregate_html = (
        '<tr><td style="padding:16px 28px 0;">'
        '<div style="margin-bottom:6px;font-size:12px;font-weight:700;color:#667085;">'
        "失败运行 Job 合计</div>"
        f'<div>{_summary_pills(aggregate_values)}</div>'
        "</td></tr>"
        if any(aggregate_values.values())
        else ""
    )

    cards_html = "".join(
        _alert_card(
            item,
            target=target,
            wf=wf,
            window_label=window_label,
            workflow_url=workflow_url,
            actions_url=actions_url,
        )
        for item in rows_data
    )
    type_summary = " · ".join(
        f"{TYPE_LABELS[key]} {type_counts.get(key, 0)}"
        for key in ("failure", "missing", "stuck")
    )
    preheader = (
        f"{repo_slug} · {getattr(wf, 'workflow_name', '')} 共 {total} 条异常：{type_summary}"
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<title>Workflow 异常告警</title></head>
<body style="margin:0;padding:0;background:#f2f4f7;color:#344054;
font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,'PingFang SC','Microsoft YaHei',sans-serif;
-webkit-text-size-adjust:100%;">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;mso-hide:all;font-size:1px;line-height:1px;color:#f2f4f7;">{esc(preheader)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#f2f4f7">
<tr><td align="center" style="padding:24px 12px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
style="width:100%;max-width:760px;border-collapse:separate;background:#ffffff;border:1px solid #e4e9f2;border-radius:12px;">
  <tr><td bgcolor="#dc2626" style="height:4px;font-size:0;line-height:0;">&nbsp;</td></tr>
  <tr><td bgcolor="#0f172a" style="padding:24px 28px 20px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
      <tr>
        <td valign="top">
          <div style="font-size:11px;font-weight:700;letter-spacing:1.2px;color:#94a3b8;">vLLM ASCEND · 定时 WORKFLOW 监控</div>
          <div style="margin-top:10px;font-size:24px;font-weight:700;line-height:1.3;color:#ffffff;">Workflow 异常告警</div>
          <div style="margin-top:8px;font-size:14px;line-height:1.5;color:#cbd5e1;">{esc(repo_slug)} · {esc(getattr(wf, 'workflow_name', '') or '-')}</div>
        </td>
        <td align="right" valign="top" style="white-space:nowrap;">
          <span style="display:inline-block;padding:7px 13px;border-radius:999px;background:#dc2626;color:#ffffff;font-size:13px;font-weight:700;">{total} 条异常</span>
        </td>
      </tr>
    </table>
  </td></tr>
  <tr><td style="padding:20px 28px 0;">{metrics_html}</td></tr>
  <tr><td style="padding:16px 28px 0;">{info_html}</td></tr>
  {aggregate_html}
  <tr><td style="padding:24px 28px 0;">
    <div style="margin-bottom:12px;font-size:16px;font-weight:700;color:#101828;">异常明细</div>
    {cards_html}
  </td></tr>
  <tr><td style="padding:8px 28px 24px;">
    <div style="border-top:1px solid #eef1f5;padding-top:12px;color:#98a2b3;font-size:12px;line-height:1.85;">
      按触发/启动时间倒序排列；同一次运行仅汇总为一条告警，可在 GitHub Run 中查看完整日志。<br>
      生成时间：{esc(_fmt_dt(now, tz_name))}（{esc(tz_name)}）<br>
      vLLM Ascend Dashboard 定时 Workflow 监控自动发送
    </div>
  </td></tr>
</table>
</td></tr>
</table>
</body></html>"""
