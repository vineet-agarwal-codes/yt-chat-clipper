"""
Visualizer and Dashboard Generator for Live Chat Highlights
Outputs PNG timeline graphs and interactive HTML clipper dashboards.
"""

import json
from typing import Any, Dict, List
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
from chat_fetcher import format_seconds


def generate_timeline_chart(
    timeline: List[Dict[str, Any]],
    clips: List[Dict[str, Any]],
    video_title: str,
    output_path: str
):
    """Generate a clean visual graph of chat velocity and clip highlight zones."""
    if not timeline:
        return

    times_sec = [w['start_sec'] for w in timeline]
    rates = [w['rate_per_min'] for w in timeline]

    fig, ax = plt.subplots(figsize=(12, 5), dpi=150)
    fig.patch.set_facecolor('#18181b')
    ax.set_facecolor('#09090b')

    # Plot velocity curve
    ax.plot(times_sec, rates, color='#38bdf8', linewidth=1.8, label='Chat Velocity (msgs/min)')
    ax.fill_between(times_sec, rates, color='#38bdf8', alpha=0.15)

    # Highlight clip intervals
    colors = ['#f43f5e', '#a855f7', '#ec4899', '#f97316', '#eab308']
    for idx, clip in enumerate(clips[:6]):
        c = colors[idx % len(colors)]
        ax.axvspan(
            clip['clip_start_sec'],
            clip['clip_end_sec'],
            color=c,
            alpha=0.25,
            label=f"Clip #{idx+1} ({clip['clip_start_str']})" if idx < 3 else None
        )
        # Annotation arrow on peak
        ax.annotate(
            f"#{idx+1} {clip['peak_time_str']}",
            xy=((clip['clip_start_sec'] + clip['clip_end_sec'])/2, clip['peak_rate_per_min']),
            xytext=(0, 10),
            textcoords='offset points',
            ha='center',
            fontsize=8,
            color='#ffffff',
            weight='bold',
            bbox=dict(boxstyle='round,pad=0.2', facecolor=c, edgecolor='none', alpha=0.8)
        )

    # Styling
    ax.set_title(f"Live Chat Velocity & Detected Clip Moments\n{video_title}", color='#f4f4f5', fontsize=12, pad=12)
    ax.set_xlabel("Stream Timeline (HH:MM:SS)", color='#a1a1aa', fontsize=10)
    ax.set_ylabel("Messages / Minute", color='#a1a1aa', fontsize=10)

    def time_formatter(x, pos):
        return format_seconds(x)

    ax.xaxis.set_major_formatter(ticker.FuncFormatter(time_formatter))
    ax.tick_params(colors='#a1a1aa', which='both')
    ax.grid(True, linestyle='--', alpha=0.15, color='#71717a')

    for spine in ax.spines.values():
        spine.set_color('#27272a')

    ax.legend(facecolor='#18181b', edgecolor='#27272a', labelcolor='#e4e4e7', loc='upper right')
    plt.tight_layout()
    plt.savefig(output_path, facecolor=fig.get_facecolor(), edgecolor='none')
    plt.close()


def generate_html_dashboard(
    video_info: Dict[str, Any],
    timeline: List[Dict[str, Any]],
    clips: List[Dict[str, Any]],
    total_messages: int,
    output_path: str
):
    """Generate a modern, responsive HTML clipper dashboard."""
    chart_labels = [w['start_str'] for w in timeline]
    chart_data = [w['rate_per_min'] for w in timeline]

    clips_html = ""
    for idx, c in enumerate(clips):
        tags_html = " ".join(f'<span class="badge">{t}</span>' for t in c.get('top_reactions', []))
        clips_html += f"""
        <tr>
            <td class="font-bold">#{idx + 1}</td>
            <td><span class="timestamp">{c['clip_start_str']} &rarr; {c['clip_end_str']}</span></td>
            <td>{c['duration_sec']}s</td>
            <td><strong class="text-rose">{c['peak_rate_per_min']}</strong> msgs/min</td>
            <td>{c['total_messages']}</td>
            <td>{tags_html}</td>
            <td>
                <a href="{c['youtube_url']}" target="_blank" class="btn-play">
                    ▶ Open on YouTube
                </a>
            </td>
        </tr>
        """

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Stream Highlights & Clipper Report - {video_info.get('title', '')}</title>
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <style>
        :root {{
            --bg: #09090b;
            --card: #18181b;
            --border: #27272a;
            --text: #f4f4f5;
            --text-muted: #a1a1aa;
            --accent: #38bdf8;
            --rose: #f43f5e;
            --emerald: #10b981;
        }}
        body {{
            margin: 0;
            padding: 24px;
            background-color: var(--bg);
            color: var(--text);
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
        }}
        .container {{
            max-width: 1200px;
            margin: 0 auto;
        }}
        header {{
            margin-bottom: 24px;
            padding-bottom: 16px;
            border-bottom: 1px solid var(--border);
        }}
        h1 {{
            font-size: 22px;
            margin: 0 0 8px 0;
            color: var(--text);
        }}
        .meta {{
            color: var(--text-muted);
            font-size: 14px;
            display: flex;
            gap: 16px;
            flex-wrap: wrap;
        }}
        .stats-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 16px;
            margin-bottom: 24px;
        }}
        .stat-card {{
            background: var(--card);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 16px;
        }}
        .stat-title {{
            color: var(--text-muted);
            font-size: 12px;
            text-transform: uppercase;
            font-weight: 600;
        }}
        .stat-value {{
            font-size: 24px;
            font-weight: 700;
            margin-top: 4px;
            color: var(--accent);
        }}
        .card {{
            background: var(--card);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 20px;
            margin-bottom: 24px;
        }}
        .card-title {{
            font-size: 16px;
            font-weight: 600;
            margin-bottom: 16px;
        }}
        table {{
            width: 100%;
            border-collapse: collapse;
            font-size: 14px;
            text-align: left;
        }}
        th {{
            color: var(--text-muted);
            font-weight: 600;
            padding: 10px 12px;
            border-bottom: 1px solid var(--border);
        }}
        td {{
            padding: 12px;
            border-bottom: 1px solid var(--border);
        }}
        tr:hover td {{
            background-color: rgba(255, 255, 255, 0.02);
        }}
        .timestamp {{
            font-family: monospace;
            background: #27272a;
            padding: 2px 6px;
            border-radius: 4px;
            color: #38bdf8;
        }}
        .badge {{
            display: inline-block;
            background: rgba(56, 189, 248, 0.15);
            color: #38bdf8;
            padding: 2px 6px;
            border-radius: 4px;
            font-size: 11px;
            margin-right: 4px;
        }}
        .text-rose {{ color: var(--rose); }}
        .btn-play {{
            display: inline-block;
            background: #ef4444;
            color: #ffffff;
            text-decoration: none;
            padding: 6px 12px;
            border-radius: 6px;
            font-size: 12px;
            font-weight: 600;
            transition: background 0.15s;
        }}
        .btn-play:hover {{
            background: #dc2626;
        }}
        .chart-box {{
            height: 320px;
            position: relative;
        }}
    </style>
</head>
<body>
    <div class="container">
        <header>
            <h1>🎬 {video_info.get('title', 'Stream Highlights')}</h1>
            <div class="meta">
                <span>Channel: <strong>{video_info.get('channel_name', 'Unknown')}</strong></span>
                <span>Video ID: <code>{video_info.get('video_id', '')}</code></span>
                <span>Total Messages Analyzed: <strong>{total_messages:,}</strong></span>
                <span>Detected Clips: <strong>{len(clips)}</strong></span>
            </div>
        </header>

        <div class="stats-grid">
            <div class="stat-card">
                <div class="stat-title">Total Chat Messages</div>
                <div class="stat-value">{total_messages:,}</div>
            </div>
            <div class="stat-card">
                <div class="stat-title">Top Peak Velocity</div>
                <div class="stat-value">{clips[0]['peak_rate_per_min'] if clips else 0} <span style="font-size:14px;color:var(--text-muted)">msgs/min</span></div>
            </div>
            <div class="stat-card">
                <div class="stat-title">Recommended Clips</div>
                <div class="stat-value">{len(clips)}</div>
            </div>
        </div>

        <div class="card">
            <div class="card-title">📈 Chat Volume & Velocity Timeline</div>
            <div class="chart-box">
                <canvas id="timelineChart"></canvas>
            </div>
        </div>

        <div class="card">
            <div class="card-title">🔥 Detected Clip Highlights (Ranked by Reaction Velocity)</div>
            <table>
                <thead>
                    <tr>
                        <th>#</th>
                        <th>Recommended Clip Window</th>
                        <th>Duration</th>
                        <th>Peak Rate</th>
                        <th>Messages</th>
                        <th>Top Chat Reactions</th>
                        <th>Action</th>
                    </tr>
                </thead>
                <tbody>
                    {clips_html}
                </tbody>
            </table>
        </div>
    </div>

    <script>
        const ctx = document.getElementById('timelineChart').getContext('2d');
        const labels = {json.dumps(chart_labels)};
        const data = {json.dumps(chart_data)};

        new Chart(ctx, {{
            type: 'line',
            data: {{
                labels: labels,
                datasets: [{{
                    label: 'Chat Velocity (messages/min)',
                    data: data,
                    borderColor: '#38bdf8',
                    backgroundColor: 'rgba(56, 189, 248, 0.1)',
                    borderWidth: 2,
                    pointRadius: 1,
                    fill: true,
                    tension: 0.3
                }}]
            }},
            options: {{
                responsive: true,
                maintainAspectRatio: false,
                plugins: {{
                    legend: {{ labels: {{ color: '#a1a1aa' }} }}
                }},
                scales: {{
                    x: {{
                        ticks: {{ color: '#71717a', maxTicksLimit: 12 }},
                        grid: {{ color: '#27272a' }}
                    }},
                    y: {{
                        ticks: {{ color: '#71717a' }},
                        grid: {{ color: '#27272a' }}
                    }}
                }}
            }}
        }});
    </script>
</body>
</html>
"""
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(html_content)
