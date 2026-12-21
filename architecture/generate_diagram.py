#!/usr/bin/env python3
"""Generate the scalable web application diagram from one spec.

Outputs (next to this script): architecture.drawio (editable, uses draw.io's AWS icon library),
architecture.svg and architecture.png (self-drawn AWS-style icons; PNG needs `rsvg-convert`).
"""
import html
import os
import shutil
import subprocess

OUT = os.path.dirname(os.path.abspath(__file__))
W, H = 1780, 1190
CARD_H = 58

NET, COMPUTE, GENERIC = "#8C4FFF", "#ED7100", "#232F3E"
STORAGE, DATABASE, SECURITY, MGMT = "#7AA116", "#C925D1", "#DD344C", "#E7157B"

# id: (cx, cy, name, subtitle (str or list), colour, icon, draw.io icon, width)
NODES = {
    "users":  (70, 400, "Users", "Internet", GENERIC, "users", "mxgraph.aws4.users", 120),
    "admin":  (70, 800, "Admin", "engineer", GENERIC, "users", "mxgraph.aws4.user", 120),
    "r53":    (1070, 150, "Route 53", "alias to ALB, health checks", NET, "zone", "mxgraph.aws4.route_53", 230),
    "cf":     (285, 400, "CloudFront", "cache static assets", NET, "cf", "mxgraph.aws4.cloudfront", 190),
    "s3":     (285, 570, "S3 bucket", "static assets (OAC)", STORAGE, "s3", "mxgraph.aws4.s3", 190),
    "igw":    (540, 330, "Internet gateway", "VPC entry point", NET, "igw", "mxgraph.aws4.internet_gateway", 170),
    "alb":    (1070, 330, "Application LB", "listeners 80/443, rules", NET, "alb", "mxgraph.aws4.application_load_balancer", 230),
    "waf":    (1640, 330, "AWS WAF", "OWASP Top 10 rules", SECURITY, "waf", "mxgraph.aws4.waf", 190),
    "nat1":   (780, 400, "NAT gateway", "10.0.1.0/24, Elastic IP", NET, "nat", "mxgraph.aws4.nat_gateway", 190),
    "nat2":   (1360, 400, "NAT gateway", "10.0.2.0/24, Elastic IP", NET, "nat", "mxgraph.aws4.nat_gateway", 190),
    "ec1":    (780, 590, "EC2 web server", "10.0.11.0/24, AZ a", COMPUTE, "ec2", "mxgraph.aws4.ec2", 190),
    "scal":   (1070, 590, "Scaling policies", ["target tracking: CPU 50%", "step scaling on CPU spikes"], COMPUTE, "asg", "mxgraph.aws4.auto_scaling2", 230),
    "ec2":    (1360, 590, "EC2 web server", "10.0.12.0/24, AZ b", COMPUTE, "ec2", "mxgraph.aws4.ec2", 190),
    "rds1":   (780, 770, "RDS primary", "MySQL, 10.0.21.0/24, AZ a", DATABASE, "rds", "mxgraph.aws4.rds", 210),
    "rds2":   (1360, 770, "RDS standby", "sync copy, 10.0.22.0/24, AZ b", DATABASE, "rds", "mxgraph.aws4.rds", 210),
    "cw":     (1640, 560, "CloudWatch", "dashboard, alarms, logs", MGMT, "cw", "mxgraph.aws4.cloudwatch_2", 190),
    "sns":    (1640, 700, "SNS topic", "e-mail notifications", MGMT, "sns", "mxgraph.aws4.sns", 190),
    "ssm":    (550, 800, "Session Manager", "Systems Manager", MGMT, "ssm", "mxgraph.aws4.systems_manager", 170),
}
INTERNET = None

GROUPS = [  # id, label, x, y, w, h, kind
    ("edge", "Edge and static content", 150, 215, 260, 455, "zone"),
    ("cloud", "AWS Cloud (one Region)", 450, 100, 1320, 785, "cloud"),
    ("vpc", "VPC  10.0.0.0/16", 640, 215, 860, 645, "vpc"),
    ("sn_pub", "Public subnets  10.0.1.0/24 (AZ a)  10.0.2.0/24 (AZ b)", 660, 275, 820, 170, "subnet"),
    ("sn_app", "Private app subnets  10.0.11.0/24, 10.0.12.0/24", 660, 465, 820, 200, "subnet", 110),
    ("asg", "Auto Scaling group  min 2, desired 2, max 6", 672, 520, 796, 135, "asg", 215),
    ("sn_db", "Private data subnets  10.0.21.0/24, 10.0.22.0/24", 660, 685, 820, 160, "subnet", 140),
]

AZ_LABELS = [("Availability Zone a", 780, 262), ("Availability Zone b", 1360, 262)]

TUN = "tunnel"
# kind: main / lan / alt;  arrows: "end", "both", "none"
EDGES = [
    dict(pts=[(70, 371), (70, 150), (975, 150)], kind="lan", arrow="end", src=("users", "t"), dst=("r53", "l")),
    dict(pts=[(130, 400), (190, 400)], kind="main", arrow="end", src=("users", "r"), dst=("cf", "l")),
    dict(pts=[(285, 429), (285, 541)], kind="main", arrow="end", src=("cf", "b"), dst=("s3", "t")),
    dict(pts=[(70, 429), (70, 720), (500, 720), (500, 359)], kind="main", arrow="end"),
    dict(pts=[(625, 330), (955, 330)], kind="main", arrow="end", src=("igw", "r"), dst=("alb", "l")),
    dict(pts=[(1070, 179), (1070, 301)], kind="alt", arrow="end", src=("r53", "b"), dst=("alb", "t")),
    dict(pts=[(1545, 330), (1185, 330)], kind="main", arrow="end", src=("waf", "l"), dst=("alb", "r")),
    dict(pts=[(1070, 359), (1070, 505)], kind="main", arrow="none"),
    dict(pts=[(1070, 505), (800, 505), (800, 561)], kind="main", arrow="end"),
    dict(pts=[(1070, 505), (1340, 505), (1340, 561)], kind="main", arrow="end"),
    dict(pts=[(685, 400), (580, 400), (580, 359)], kind="alt", arrow="end"),
    dict(pts=[(720, 561), (720, 429)], kind="alt", arrow="end"),
    dict(pts=[(1420, 561), (1420, 429)], kind="alt", arrow="end"),
    dict(pts=[(780, 619), (780, 741)], kind="main", arrow="end", src=("ec1", "b"), dst=("rds1", "t")),
    dict(pts=[(1360, 619), (1360, 741)], kind="alt", arrow="end", src=("ec2", "b"), dst=("rds2", "t")),
    dict(pts=[(885, 770), (1255, 770)], kind="main", arrow="both", src=("rds1", "r"), dst=("rds2", "l")),
    dict(pts=[(550, 771), (550, 590), (685, 590)], kind="alt", arrow="end"),
    dict(pts=[(130, 800), (465, 800)], kind="lan", arrow="end", src=("admin", "r"), dst=("ssm", "l")),
    dict(pts=[(1545, 560), (1470, 560)], kind="lan", arrow="both"),
    dict(pts=[(1640, 589), (1640, 671)], kind="main", arrow="end", src=("cw", "b"), dst=("sns", "t")),
]

EDGE_TEXTS = [  # text, x, y, anchor
    ("DNS lookup", 330, 142, "middle"),
    ("origin (OAC)", 297, 490, "start"),
    ("HTTPS 443, dynamic requests", 285, 712, "middle"),
    ("alias A record + health check", 1079, 203, "start"),
    ("web ACL", 1365, 322, "middle"),
    ("forward to target group (HTTP 80)", 1085, 497, "start"),
    ("MySQL 3306", 792, 722, "start"),
    ("after failover", 1372, 722, "start"),
    ("synchronous replication", 1070, 762, "middle"),
    ("IAM + MFA", 300, 792, "middle"),
    ("alarm", 1652, 634, "start"),
]

# badges: (label, x, y, colour)
BADGES = [
    ("1", 200, 150, GENERIC),
    ("2", 160, 400, GENERIC),
    ("3", 790, 330, GENERIC),
    ("4", 930, 505, GENERIC),
    ("5", 780, 690, GENERIC),
    ("6", 620, 400, GENERIC),
    ("7", 550, 690, GENERIC),
    ("8", 1522, 560, GENERIC),
]

NOTES = [  # text, x, y
    ("Alarms: ALB 5xx, unhealthy hosts,", 1545, 770),
    ("ASG CPU, RDS CPU and free storage.", 1545, 786),
]

TITLE = "Scalable Web Application: ALB, Auto Scaling, CloudFront and Multi-AZ RDS"
SUBTITLE = "EC2 web tier in private subnets across two Availability Zones + WAF + Route 53 + Session Manager + CloudWatch and SNS"

LEGEND = [
    ("1", "Users resolve the app name in Route 53 (alias to the ALB)"),
    ("2", "Static assets: CloudFront cache, private S3 origin (OAC)"),
    ("3", "Dynamic requests: internet gateway, then ALB behind WAF"),
    ("4", "ALB forwards to the target group in the private subnets"),
    ("5", "Web servers read and write RDS MySQL (Multi-AZ)"),
    ("6", "Private servers reach the internet via the NAT gateway"),
    ("7", "Admins use Session Manager, no bastion or SSH"),
    ("8", "CloudWatch alarms scale the ASG and notify through SNS"),
]
TABLE_TITLE = "Security layers"
TABLE_ROWS = [
    ("WAF on the ALB", "AWS managed rules (OWASP Top 10)"),
    ("NACL, public subnets", "80/443 and return traffic in"),
    ("NACL, app subnets", "VPC traffic and return traffic in"),
    ("NACL, data subnets", "3306 from the app subnets only"),
    ("ALB security group", "80/443 from the internet"),
    ("Web security group", "80 from the ALB group only"),
    ("DB security group", "3306 from the web group only"),
    ("Instance access", "Session Manager, no inbound SSH"),
]
BULLETS_TITLE = "Scale and recover"
BULLETS = [
    "Target tracking: keep average CPU near 50%",
    "Step scaling: more instances while CPU stays above 70%",
    "ALB health check on /health, unhealthy hosts replaced",
    "Instances spread over two AZs (min 2, max 6)",
    "RDS Multi-AZ: automatic failover to the standby",
    "Route 53 health check on the ALB endpoint",
    "CloudWatch dashboard, alarms to SNS e-mail",
]
BOX_Y, BOX_H = 910, 250
BOXES = {"legend": (20, 600), "table": (640, 560), "bullets": (1220, 540)}


def esc(t):
    return html.escape(t, quote=True)


def lines_of(sub):
    return sub if isinstance(sub, list) else [sub]


def box(nid):
    cx, cy, _n, sub, *_r, w = NODES[nid]
    h = CARD_H if len(lines_of(sub)) == 1 else 74
    return cx - w / 2, cy - h / 2, w, h


# ----------------------------------------------------------------------------- icon pictograms (40x40, white line art)
def glyph(kind):
    cloud = '<path d="M11 27h18a6 6 0 0 0 .8-11.9A8 8 0 0 0 14.4 14 6.5 6.5 0 0 0 11 27z"/>'
    return {
        "vpc": cloud + '<rect x="16.5" y="20" width="9" height="6.5" rx="1" fill="#fff" stroke="none"/><path d="M18.5 20v-2a2.5 2.5 0 0 1 5 0v2"/>',
        "ec2": '<rect x="12" y="12" width="16" height="16" rx="2"/><rect x="16.5" y="16.5" width="7" height="7" rx="1"/><path d="M16 12V7M20 12V7M24 12V7M16 33v-5M20 33v-5M24 33v-5M12 16H7M12 20H7M12 24H7M33 16h-5M33 20h-5M33 24h-5"/>',
        "users": '<circle cx="20" cy="13" r="5.5"/><path d="M8 33c0-7 5-11 12-11s12 4 12 11z"/>',
        "zone": '<circle cx="20" cy="20" r="12"/><path d="M8 20h24M20 8c-5 4-5 20 0 24M20 8c5 4 5 20 0 24"/>',
        "cf": '<circle cx="20" cy="20" r="11"/><circle cx="20" cy="20" r="4"/><path d="M20 4v5M20 31v5M4 20h5M31 20h5"/>',
        "s3": '<path d="M9 13c0-2 5-3.5 11-3.5s11 1.5 11 3.5-5 3.5-11 3.5S9 15 9 13z"/><path d="M9 13l3 19c.3 1.4 4 2.5 8 2.5s7.7-1.1 8-2.5l3-19"/>',
        "igw": '<path d="M8 33V17a12 12 0 0 1 24 0v16M14 33V18a6 6 0 0 1 12 0v15"/>',
        "alb": '<rect x="14" y="6" width="12" height="8" rx="1.5"/><path d="M20 14v6M10 20h20M10 20v6M20 20v6M30 20v6"/><rect x="5" y="26" width="10" height="8" rx="1"/><rect x="15" y="26" width="10" height="8" rx="1"/><rect x="25" y="26" width="10" height="8" rx="1"/>',
        "waf": '<path d="M20 6l11 4v9c0 7-5 12-11 15C14 31 9 26 9 19v-9z"/><path d="M15 20l4 4 7-8"/>',
        "nat": '<rect x="8" y="14" width="24" height="18" rx="2"/><path d="M20 28V18M15.5 22.5L20 18l4.5 4.5"/><path d="M14 14V9h12v5"/>',
        "asg": '<rect x="6" y="22" width="10" height="10" rx="1.5"/><rect x="18" y="22" width="10" height="10" rx="1.5"/><rect x="12" y="8" width="10" height="10" rx="1.5"/><path d="M30 14h6M33 11l3 3-3 3"/>',
        "rds": '<ellipse cx="20" cy="11" rx="10" ry="4"/><path d="M10 11v18c0 2.2 4.5 4 10 4s10-1.8 10-4V11M10 20c0 2.2 4.5 4 10 4s10-1.8 10-4"/>',
        "cw": '<circle cx="20" cy="20" r="12"/><path d="M12 25l5-6 4 3 7-9"/>',
        "sns": '<path d="M10 28h20l-3-4v-7a7 7 0 0 0-14 0v7z"/><path d="M17 31a3 3 0 0 0 6 0"/>',
        "ssm": '<rect x="6" y="9" width="28" height="22" rx="2.5"/><path d="M12 17l5 4-5 4M20 26h8"/>',
    }[kind]


def icon_svg(kind, x, y, size, colour, rounded=True):
    scale = size / 40
    return (
        f'<g transform="translate({x},{y}) scale({scale})">'
        f'<rect width="40" height="40" rx="5" fill="{colour}"/>'
        f'<g fill="none" stroke="#fff" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">{glyph(kind)}</g></g>'
    )


def route53_label(kind):  # draws "53" on the plain Route 53 style icons
    return ""


# ----------------------------------------------------------------------------- SVG
def style_for(kind):
    return {
        "main": ('#232F3E', 2.5, ""),
        "lan": ('#6B7785', 1.8, ""),
        TUN: ('#ED7100', 2.6, ""),
        "alt": ('#8A94A0', 2.0, ' stroke-dasharray="8 5"'),
    }[kind]


def path_d(pts):
    return " ".join(f"{'M' if i == 0 else 'L'}{x},{y}" for i, (x, y) in enumerate(pts))


def svg():
    o = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" font-family="Liberation Sans, Arial, Helvetica, sans-serif">',
        '<defs>',
    ]
    for name, colour in (("a-main", "#232F3E"), ("a-lan", "#6B7785"), ("a-tun", "#ED7100"), ("a-alt", "#8A94A0")):
        o.append(f'<marker id="{name}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{colour}"/></marker>')
    o += ['</defs>', f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
          f'<text x="20" y="34" font-size="22" font-weight="bold" fill="#232F3E">{esc(TITLE)}</text>',
          f'<text x="20" y="56" font-size="13" fill="#687078">{esc(SUBTITLE)}</text>']

    for gid, label, x, y, w, h, kind, *opt in GROUPS:
        dx = opt[0] if opt else 10
        if kind == "cloud":
            o.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="none" stroke="#232F3E" stroke-width="2"/>')
            o.append(f'<text x="{x + 12}" y="{y + 22}" font-size="15" font-weight="bold" fill="#232F3E">{esc(label)}</text>')
        elif kind == "onprem":
            o.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#F7F9FA" stroke="#5A6C86" stroke-width="2" stroke-dasharray="9 5"/>')
            o.append(icon_svg("dc", x + 8, y + 6, 26, "#5A6C86"))
            o.append(f'<text x="{x + 42}" y="{y + 24}" font-size="14" font-weight="bold" fill="#232F3E">{esc(label)}</text>')
        elif kind == "vpc":
            o.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#ffffff" stroke="{NET}" stroke-width="2"/>')
            o.append(icon_svg("vpc", x + 8, y + 5, 24, NET))
            o.append(f'<text x="{x + 40}" y="{y + 22}" font-size="13.5" font-weight="bold" fill="#232F3E">{esc(label)}</text>')
        elif kind == "subnet":
            o.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="4" fill="#E9F3FA" stroke="#147EBA" stroke-width="1.3"/>')
            o.append(f'<text x="{x + dx}" y="{y + 17}" font-size="11.5" fill="#147EBA">{esc(label)}</text>')
        elif kind == "asg":
            o.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#FFF8F1" stroke="#ED7100" stroke-width="1.5" stroke-dasharray="7 4"/>')
            o.append(icon_svg("asg", x + dx - 28, y + h - 28, 20, COMPUTE))
            o.append(f'<text x="{x + dx}" y="{y + h - 12}" font-size="12" font-weight="bold" fill="#B85A00">{esc(label)}</text>')
        else:
            o.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="#F7F9FA" stroke="#8C98A4" stroke-width="1.3" stroke-dasharray="7 5"/>')
            o.append(f'<text x="{x + 12}" y="{y + 22}" font-size="13" font-weight="bold" fill="#545B64">{esc(label)}</text>')

    for e in EDGES:
        colour, width, dash = style_for(e["kind"])
        marker = {"main": "a-main", "lan": "a-lan", TUN: "a-tun", "alt": "a-alt"}[e["kind"]]
        ends = ""
        if e["arrow"] in ("end", "both"):
            ends += f' marker-end="url(#{marker})"'
        if e["arrow"] == "both":
            ends += f' marker-start="url(#{marker})"'
        o.append(f'<path d="{path_d(e["pts"])}" fill="none" stroke="{colour}" stroke-width="{width}"{dash}{ends} stroke-linejoin="round"/>')

    for text, x, y in AZ_LABELS:
        o.append(f'<text x="{x}" y="{y}" font-size="12" font-weight="bold" fill="#545B64" text-anchor="middle">{esc(text)}</text>')

    for text, x, y, a in EDGE_TEXTS:
        w = len(text) * 5.7 + 8
        left = {"middle": x - w / 2, "start": x - 3, "end": x - w + 3}[a]
        o.append(f'<rect x="{left}" y="{y - 12}" width="{w}" height="16" fill="#ffffff" fill-opacity="0.92"/>')
        o.append(f'<text x="{x}" y="{y}" font-size="11" fill="#545B64" text-anchor="{a}">{esc(text)}</text>')
    for text, x, y in NOTES:
        o.append(f'<text x="{x}" y="{y}" font-size="11" font-style="italic" fill="#687078">{esc(text)}</text>')

    for nid, (cx, cy, name, sub, colour, ic, _d, w) in NODES.items():
        x, y, _w, h = box(nid)
        o.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="7" fill="#ffffff" stroke="#9AA5B1" stroke-width="1.5"/>')
        o.append(icon_svg(ic, x + 8, cy - 17, 34, colour))
        subs = lines_of(sub)
        top = cy - (3 if len(subs) == 1 else 15)
        o.append(f'<text x="{x + 49}" y="{top}" font-size="12.5" font-weight="bold" fill="#232F3E">{esc(name)}</text>')
        for i, s in enumerate(subs):
            o.append(f'<text x="{x + 49}" y="{top + 16 + i * 13}" font-size="10.5" fill="#687078">{esc(s)}</text>')

    for label, bx, by, colour in BADGES:
        o.append(f'<circle cx="{bx}" cy="{by}" r="11" fill="{colour}" stroke="#ffffff" stroke-width="2"/>')
        o.append(f'<text x="{bx}" y="{by + 4}" font-size="11" font-weight="bold" fill="#ffffff" text-anchor="middle">{label}</text>')

    # bottom boxes
    lx, lw = BOXES["legend"]
    o.append(f'<rect x="{lx}" y="{BOX_Y}" width="{lw}" height="{BOX_H}" rx="8" fill="#ffffff" stroke="#9AA5B1"/>')
    o.append(f'<text x="{lx + 12}" y="{BOX_Y + 22}" font-size="13" font-weight="bold" fill="#232F3E">Traffic flow</text>')
    for i, (badge, line) in enumerate(LEGEND, 1):
        y = BOX_Y + 24 + i * 21
        o.append(f'<circle cx="{lx + 20}" cy="{y - 4}" r="8.5" fill="{GENERIC}"/>')
        o.append(f'<text x="{lx + 20}" y="{y}" font-size="9.5" font-weight="bold" fill="#ffffff" text-anchor="middle">{badge}</text>')
        o.append(f'<text x="{lx + 38}" y="{y}" font-size="11.5" fill="#232F3E">{esc(line)}</text>')
    yk = BOX_Y + BOX_H - 14
    o.append(f'<line x1="{lx + 12}" y1="{yk - 4}" x2="{lx + 44}" y2="{yk - 4}" stroke="#232F3E" stroke-width="2.5"/>')
    o.append(f'<text x="{lx + 52}" y="{yk}" font-size="11" fill="#545B64">request path</text>')
    o.append(f'<line x1="{lx + 150}" y1="{yk - 4}" x2="{lx + 182}" y2="{yk - 4}" stroke="#8A94A0" stroke-width="2" stroke-dasharray="8 5"/>')
    o.append(f'<text x="{lx + 190}" y="{yk}" font-size="11" fill="#545B64">egress, admin access, failover</text>')

    tx, tw = BOXES["table"]
    o.append(f'<rect x="{tx}" y="{BOX_Y}" width="{tw}" height="{BOX_H}" rx="8" fill="#ffffff" stroke="#9AA5B1"/>')
    o.append(f'<text x="{tx + 12}" y="{BOX_Y + 22}" font-size="13" font-weight="bold" fill="#232F3E">{esc(TABLE_TITLE)}</text>')
    for i, (a_, b_) in enumerate(TABLE_ROWS, 1):
        y = BOX_Y + 24 + i * 25
        if i % 2 == 0:
            o.append(f'<rect x="{tx + 8}" y="{y - 16}" width="{tw - 16}" height="22" fill="#F3F5F7"/>')
        o.append(f'<text x="{tx + 16}" y="{y}" font-size="12" fill="#545B64">{esc(a_)}</text>')
        o.append(f'<text x="{tx + 200}" y="{y}" font-size="12" font-weight="bold" fill="#232F3E">{esc(b_)}</text>')

    bx, bw = BOXES["bullets"]
    o.append(f'<rect x="{bx}" y="{BOX_Y}" width="{bw}" height="{BOX_H}" rx="8" fill="#ffffff" stroke="#9AA5B1"/>')
    o.append(f'<text x="{bx + 12}" y="{BOX_Y + 22}" font-size="13" font-weight="bold" fill="#232F3E">{esc(BULLETS_TITLE)}</text>')
    for i, item in enumerate(BULLETS):
        o.append(f'<circle cx="{bx + 20}" cy="{BOX_Y + 48 + i * 27}" r="2.6" fill="{COMPUTE}"/>')
        o.append(f'<text x="{bx + 32}" y="{BOX_Y + 52 + i * 27}" font-size="12" fill="#232F3E">{esc(item)}</text>')
    o.append("</svg>")
    return "\n".join(o)


# ----------------------------------------------------------------------------- draw.io
def drawio():
    c = []
    geo = lambda x, y, w, h: f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/>'
    base = "points=[[0,0],[0.25,0],[0.5,0],[0.75,0],[1,0],[1,0.25],[1,0.5],[1,0.75],[1,1],[0.75,1],[0.5,1],[0.25,1],[0,1],[0,0.75],[0,0.5],[0,0.25]];outlineConnect=0;gradientColor=none;html=1;whiteSpace=wrap;fontSize=12;fontStyle=0;container=0;pointerEvents=0;collapsible=0;recursiveResize=0;shape=mxgraph.aws4.group;verticalAlign=top;align=left;spacingLeft=30;"
    styles = {
        "cloud": base + "grIcon=mxgraph.aws4.group_aws_cloud_alt;strokeColor=#232F3E;fillColor=none;fontColor=#232F3E;fontStyle=1;fontSize=14;",
        "onprem": base + "grIcon=mxgraph.aws4.group_corporate_data_center;strokeColor=#5A6C86;fillColor=#F7F9FA;fontColor=#232F3E;dashed=1;fontStyle=1;fontSize=13;",
        "vpc": base + "grIcon=mxgraph.aws4.group_vpc2;strokeColor=#8C4FFF;fillColor=none;fontColor=#232F3E;fontStyle=1;",
        "subnet": base + "grIcon=mxgraph.aws4.group_security_group;grStroke=0;strokeColor=#147EBA;fillColor=#E9F3FA;fontColor=#147EBA;fontSize=11;spacingLeft=10;",
        "asg": base.replace("verticalAlign=top", "verticalAlign=bottom") + "grIcon=mxgraph.aws4.group_auto_scaling_group;strokeColor=#ED7100;fillColor=#FFF8F1;dashed=1;fontColor=#B85A00;fontStyle=1;",
        "zone": "rounded=1;arcSize=2;whiteSpace=wrap;html=1;fillColor=#F7F9FA;strokeColor=#8C98A4;dashed=1;dashPattern=7 5;verticalAlign=top;align=left;spacingLeft=12;spacingTop=2;fontStyle=1;fontSize=13;fontColor=#545B64;",
    }
    for gid, label, x, y, w, h, kind, *opt in GROUPS:
        c.append(f'<mxCell id="{gid}" value="{esc(label)}" style="{styles[kind]}" vertex="1" parent="1">{geo(x, y, w, h)}</mxCell>')
    for i, (text, x, y) in enumerate(AZ_LABELS, 1):
        c.append(f'<mxCell id="az{i}" value="{esc(text)}" style="text;html=1;align=center;verticalAlign=middle;fontSize=12;fontStyle=1;fontColor=#545B64;" vertex="1" parent="1">{geo(x - 90, y - 14, 180, 18)}</mxCell>')
    for nid, (cx, cy, name, sub, colour, _g, icon, w) in NODES.items():
        x, y, _w, h = box(nid)
        subs = "&lt;br&gt;".join(esc(s) for s in lines_of(sub))
        v = f'&lt;b&gt;{esc(name)}&lt;/b&gt;&lt;br&gt;&lt;font style=&quot;font-size:10px&quot; color=&quot;#687078&quot;&gt;{subs}&lt;/font&gt;'
        c.append(f'<mxCell id="{nid}" value="{v}" style="rounded=1;arcSize=12;whiteSpace=wrap;html=1;align=left;verticalAlign=middle;spacingLeft=46;fillColor=#FFFFFF;strokeColor=#9AA5B1;strokeWidth=1.5;fontSize=12;fontColor=#232F3E;" vertex="1" parent="1">{geo(x, y, w, h)}</mxCell>')
        c.append(f'<mxCell id="{nid}_icon" value="" style="sketch=0;outlineConnect=0;fontColor=#232F3E;fillColor={colour};strokeColor=#ffffff;dashed=0;html=1;aspect=fixed;shape=mxgraph.aws4.resourceIcon;resIcon={icon};" vertex="1" parent="{nid}">{geo(8, h / 2 - 17, 34, 34)}</mxCell>')
    sides = {"l": (0, .5), "r": (1, .5), "t": (.5, 0), "b": (.5, 1)}
    looks = {
        "main": "strokeColor=#232F3E;strokeWidth=2.5;",
        "lan": "strokeColor=#6B7785;strokeWidth=1.8;",
        TUN: "strokeColor=#ED7100;strokeWidth=2.6;",
        "alt": "strokeColor=#8A94A0;strokeWidth=2;dashed=1;dashPattern=8 5;",
    }
    for i, e in enumerate(EDGES, 1):
        arrows = {"end": "endArrow=block;endFill=1;startArrow=none;", "both": "endArrow=block;endFill=1;startArrow=block;startFill=1;", "none": "endArrow=none;startArrow=none;"}[e["arrow"]]
        pts = e["pts"]
        attrs = ""
        extra = ""
        if e.get("src"):
            attrs += f' source="{e["src"][0]}"'
            ex, ey = sides[e["src"][1]]
            extra += f"exitX={ex};exitY={ey};exitDx=0;exitDy=0;"
        if e.get("dst"):
            attrs += f' target="{e["dst"][0]}"'
            nx, ny = sides[e["dst"][1]]
            extra += f"entryX={nx};entryY={ny};entryDx=0;entryDy=0;"
        waypoints = "".join(f'<mxPoint x="{x}" y="{y}"/>' for x, y in pts[1:-1])
        geom = (f'<mxGeometry relative="1" as="geometry"><mxPoint x="{pts[0][0]}" y="{pts[0][1]}" as="sourcePoint"/>'
                f'<mxPoint x="{pts[-1][0]}" y="{pts[-1][1]}" as="targetPoint"/>'
                + (f'<Array as="points">{waypoints}</Array>' if waypoints else "") + '</mxGeometry>')
        c.append(f'<mxCell id="edge{i}" value="" style="html=1;rounded=0;{arrows}{looks[e["kind"]]}{extra}" edge="1" parent="1"{attrs}>{geom}</mxCell>')
    for i, (text, x, y, a) in enumerate(EDGE_TEXTS, 1):
        w = int(len(text) * 6 + 10)
        left = {"middle": x - w / 2, "start": x - 3, "end": x - w + 3}[a]
        c.append(f'<mxCell id="label{i}" value="{esc(text)}" style="text;html=1;align=center;verticalAlign=middle;fontSize=11;fontColor=#545B64;" vertex="1" parent="1">{geo(left, y - 14, w, 18)}</mxCell>')
    for i, (text, x, y) in enumerate(NOTES, 1):
        c.append(f'<mxCell id="note{i}" value="{esc(text)}" style="text;html=1;align=left;verticalAlign=middle;fontSize=11;fontStyle=2;fontColor=#687078;" vertex="1" parent="1">{geo(x - 3, y - 14, 560, 18)}</mxCell>')
    for i, (label, bx, by, colour) in enumerate(BADGES, 1):
        c.append(f'<mxCell id="badge{i}" value="{label}" style="ellipse;whiteSpace=wrap;html=1;aspect=fixed;fillColor={colour};strokeColor=#ffffff;strokeWidth=2;fontColor=#ffffff;fontStyle=1;fontSize=11;" vertex="1" parent="1">{geo(bx - 11, by - 11, 22, 22)}</mxCell>')

    panel = "rounded=1;arcSize=3;whiteSpace=wrap;html=1;align=left;verticalAlign=top;spacingLeft=12;spacingTop=6;fillColor=#FFFFFF;strokeColor=#9AA5B1;fontSize=11;fontColor=#232F3E;"
    lx, lw = BOXES["legend"]
    legend = "&lt;b&gt;Traffic flow&lt;/b&gt;&lt;br&gt;&lt;br&gt;" + "&lt;br&gt;".join(f"{b}. " + esc(t) for b, t in LEGEND)
    legend += "&lt;br&gt;&lt;br&gt;&lt;i&gt;Solid: request path. Dashed: egress, admin access, failover.&lt;/i&gt;"
    c.append(f'<mxCell id="legend" value="{legend}" style="{panel}" vertex="1" parent="1">{geo(lx, BOX_Y, lw, BOX_H)}</mxCell>')
    tx, tw = BOXES["table"]
    table = f"&lt;b&gt;{esc(TABLE_TITLE)}&lt;/b&gt;&lt;br&gt;&lt;br&gt;" + "&lt;br&gt;".join(f"{esc(a)}: &lt;b&gt;{esc(b)}&lt;/b&gt;" for a, b in TABLE_ROWS)
    c.append(f'<mxCell id="security" value="{table}" style="{panel}" vertex="1" parent="1">{geo(tx, BOX_Y, tw, BOX_H)}</mxCell>')
    bx, bw = BOXES["bullets"]
    bullets = f"&lt;b&gt;{esc(BULLETS_TITLE)}&lt;/b&gt;&lt;br&gt;&lt;br&gt;" + "&lt;br&gt;".join("- " + esc(i) for i in BULLETS)
    c.append(f'<mxCell id="scale" value="{bullets}" style="{panel}" vertex="1" parent="1">{geo(bx, BOX_Y, bw, BOX_H)}</mxCell>')
    title = f'&lt;b&gt;&lt;font style=&quot;font-size:22px&quot;&gt;{esc(TITLE)}&lt;/font&gt;&lt;/b&gt;&lt;br&gt;&lt;font color=&quot;#687078&quot; style=&quot;font-size:13px&quot;&gt;{esc(SUBTITLE)}&lt;/font&gt;'
    c.append(f'<mxCell id="title" value="{title}" style="text;html=1;align=left;verticalAlign=top;" vertex="1" parent="1">' + geo(20, 12, 1300, 52) + '</mxCell>')
    body = "\n        ".join(c)
    return ('<mxfile host="app.diagrams.net" agent="generate_diagram.py" version="24.0.0">\n  <diagram id="architecture" name="Architecture">\n'
            f'    <mxGraphModel dx="{W}" dy="{H}" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="{W}" pageHeight="{H}" math="0" shadow="0">\n'
            f'      <root>\n        <mxCell id="0"/>\n        <mxCell id="1" parent="0"/>\n        {body}\n      </root>\n    </mxGraphModel>\n  </diagram>\n</mxfile>\n')


def main():
    open(os.path.join(OUT, "architecture.svg"), "w", encoding="utf-8").write(svg())
    open(os.path.join(OUT, "architecture.drawio"), "w", encoding="utf-8").write(drawio())
    conv = shutil.which("rsvg-convert")
    if conv:
        subprocess.run([conv, "-z", "2", "-o", os.path.join(OUT, "architecture.png"), os.path.join(OUT, "architecture.svg")], check=True)
    print("done")


if __name__ == "__main__":
    main()
