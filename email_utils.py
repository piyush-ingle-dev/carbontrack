import smtplib
import os
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from datetime import datetime

SMTP_HOST     = os.environ.get("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT     = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER     = os.environ.get("SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
FROM_NAME     = os.environ.get("FROM_NAME", "CarbonTrack")
BASE_URL      = os.environ.get("BASE_URL", "http://localhost:5000")

EMAIL_ENABLED = bool(SMTP_USER and SMTP_PASSWORD)

def _send(to_email, subject, html_body):
    if not EMAIL_ENABLED:
        print(f"[EMAIL DISABLED] Would send '{subject}' to {to_email}")
        return
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = f"{FROM_NAME} <{SMTP_USER}>"
    msg["To"]      = to_email
    msg.attach(MIMEText(html_body, "html"))
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
        server.ehlo()
        server.starttls()
        server.login(SMTP_USER, SMTP_PASSWORD)
        server.sendmail(SMTP_USER, to_email, msg.as_string())

def _base_template(title, content, cta_text=None, cta_url=None):
    cta_block = ""
    if cta_text and cta_url:
        cta_block = f"""
        <div style="text-align:center;margin:32px 0;">
          <a href="{cta_url}"
             style="background:#27ae60;color:#fff;padding:14px 32px;
                    border-radius:8px;text-decoration:none;font-weight:600;
                    font-size:16px;display:inline-block;">
            {cta_text}
          </a>
        </div>"""
    return f"""
<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:#f7f9fc;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f7f9fc;padding:40px 20px;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0"
             style="background:#fff;border-radius:12px;overflow:hidden;
                    box-shadow:0 2px 8px rgba(0,0,0,0.08);max-width:600px;width:100%;">
        <!-- Header -->
        <tr>
          <td style="background:#27ae60;padding:28px 40px;text-align:center;">
            <h1 style="color:#fff;margin:0;font-size:24px;font-weight:700;">
              🌱 CarbonTrack
            </h1>
          </td>
        </tr>
        <!-- Body -->
        <tr>
          <td style="padding:36px 40px;">
            <h2 style="color:#2c3e50;margin:0 0 16px;font-size:20px;">{title}</h2>
            {content}
            {cta_block}
          </td>
        </tr>
        <!-- Footer -->
        <tr>
          <td style="padding:20px 40px 32px;border-top:1px solid #f0f0f0;text-align:center;">
            <p style="color:#95a5a6;font-size:12px;margin:0;">
              You're receiving this because you have a CarbonTrack account.<br>
              <a href="{BASE_URL}/profile" style="color:#27ae60;">Manage notification preferences</a>
            </p>
          </td>
        </tr>
      </table>
    </td></tr>
  </table>
</body>
</html>"""

def send_welcome_email(to_email, name):
    content = f"""
    <p style="color:#555;font-size:15px;line-height:1.7;">
      Hi {name},<br><br>
      Welcome to CarbonTrack! You've taken the first step toward understanding
      and reducing your environmental impact.
    </p>
    <div style="background:#eafaf1;border-radius:8px;padding:20px;margin:20px 0;">
      <p style="color:#1d8348;font-weight:600;margin:0 0 12px;">Here's what you can do:</p>
      <ul style="color:#555;margin:0;padding-left:20px;line-height:2;">
        <li>📊 Log your daily activities and get a CO₂ score</li>
        <li>🤖 Receive AI-generated personalized tips</li>
        <li>📈 Track your progress over time</li>
        <li>🏆 Earn badges and compete on the leaderboard</li>
      </ul>
    </div>
    <p style="color:#555;font-size:15px;">
      The average person emits <strong>12 kg of CO₂ per day</strong>.
      Let's find out where you stand and help you do better.
    </p>"""
    html = _base_template(
        f"Welcome aboard, {name}! 🌍",
        content,
        cta_text="Log Your First Day",
        cta_url=f"{BASE_URL}/log"
    )
    _send(to_email, "Welcome to CarbonTrack 🌱", html)

def send_reset_email(to_email, name, reset_url):
    content = f"""
    <p style="color:#555;font-size:15px;line-height:1.7;">
      Hi {name},<br><br>
      We received a request to reset your CarbonTrack password.
      Click the button below to set a new password.
    </p>
    <p style="color:#555;font-size:15px;">
      This link will expire in <strong>1 hour</strong>.
      If you didn't request this, you can safely ignore this email.
    </p>
    <div style="background:#fff8e1;border-radius:8px;padding:16px;margin:20px 0;
                border-left:4px solid #f39c12;">
      <p style="color:#856404;font-size:13px;margin:0;">
        ⚠️ Never share this link with anyone. CarbonTrack staff will never ask for it.
      </p>
    </div>"""
    html = _base_template(
        "Reset your password",
        content,
        cta_text="Reset Password",
        cta_url=reset_url
    )
    _send(to_email, "CarbonTrack — Password Reset Request", html)

def send_weekly_summary(to_email, name, this_week_avg, last_week_avg=None):
    if last_week_avg is not None:
        diff   = round(this_week_avg - last_week_avg, 2)
        change = f"<strong style='color:{'#27ae60' if diff<=0 else '#e74c3c'}'>"
        change += f"{'▼' if diff<=0 else '▲'} {abs(diff)} kg"
        change += f"</strong> vs last week"
    else:
        change = "First week tracked — keep going!"

    grade_color = "#27ae60" if this_week_avg <= 8 else "#f39c12" if this_week_avg <= 12 else "#e74c3c"
    content = f"""
    <p style="color:#555;font-size:15px;line-height:1.7;">
      Hi {name}, here's your weekly carbon footprint summary.
    </p>
    <div style="text-align:center;background:#f7f9fc;border-radius:12px;padding:28px;margin:20px 0;">
      <p style="color:#95a5a6;font-size:13px;margin:0 0 8px;">Your average daily CO₂ this week</p>
      <p style="font-size:48px;font-weight:700;color:{grade_color};margin:0 0 8px;">
        {this_week_avg} <span style="font-size:20px;">kg</span>
      </p>
      <p style="color:#95a5a6;font-size:14px;margin:0;">{change}</p>
    </div>
    <p style="color:#555;font-size:15px;line-height:1.7;">
      The global daily average is <strong>12 kg CO₂</strong>.
      {'You are below the global average — great work! 🎉' if this_week_avg <= 12 else 'You are above the global average — keep logging to find where to improve.'}
    </p>"""
    html = _base_template(
        f"Your Weekly Summary — {datetime.now().strftime('%B %d, %Y')}",
        content,
        cta_text="View Full Dashboard",
        cta_url=f"{BASE_URL}/dashboard"
    )
    _send(to_email, f"CarbonTrack Weekly Summary — {this_week_avg} kg avg", html)

def send_badge_email(to_email, name, badge_name, badge_desc):
    content = f"""
    <p style="color:#555;font-size:15px;line-height:1.7;">
      Hi {name},<br><br>
      Congratulations! You just earned a new badge on CarbonTrack.
    </p>
    <div style="text-align:center;background:#eafaf1;border-radius:12px;
                padding:32px;margin:20px 0;border:2px solid #a9dfbf;">
      <p style="font-size:48px;margin:0 0 12px;">🏅</p>
      <p style="font-size:22px;font-weight:700;color:#1d8348;margin:0 0 8px;">
        {badge_name}
      </p>
      <p style="color:#555;font-size:14px;margin:0;">{badge_desc}</p>
    </div>
    <p style="color:#555;font-size:15px;line-height:1.7;">
      Keep logging your daily activities to unlock more badges and
      climb the leaderboard!
    </p>"""
    html = _base_template(
        "You earned a new badge! 🏅",
        content,
        cta_text="View My Badges",
        cta_url=f"{BASE_URL}/profile"
    )
    _send(to_email, f"CarbonTrack — New Badge: {badge_name} 🏅", html)
