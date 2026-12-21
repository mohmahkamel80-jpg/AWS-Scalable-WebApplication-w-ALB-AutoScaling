#!/usr/bin/env python3
"""Generate CPU load so the Auto Scaling group scales out, and report what happened.

Needs the stack deployed with EnableLoadEndpoint=true: /burn keeps one CPU core busy for a second per request.
Only run it against your own stack. Standard library only.

  python3 scripts/load_test.py --stack-name scalable-web --duration 600 --concurrency 40
  python3 scripts/load_test.py --base-url https://app.example.com --path /
"""
import argparse
import concurrent.futures
import ssl
import sys
import time
import urllib.error
import urllib.request


def percentile(values, pct):
    """Nearest-rank percentile of a list of numbers (empty list gives 0.0)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, -(-len(ordered) * pct // 100))  # ceil
    return float(ordered[int(rank) - 1])


def summarize(results, elapsed):
    """results: list of (status_code or None, seconds). Returns a dict of simple statistics."""
    times = [t for _s, t in results]
    ok = sum(1 for s, _t in results if s is not None and 200 <= s < 300)
    return {
        "requests": len(results),
        "ok": ok,
        "failed": len(results) - ok,
        "requests_per_second": round(len(results) / elapsed, 1) if elapsed else 0.0,
        "p50_seconds": round(percentile(times, 50), 3),
        "p95_seconds": round(percentile(times, 95), 3),
        "max_seconds": round(max(times), 3) if times else 0.0,
    }


def hit(url, context):
    start = time.time()
    try:
        with urllib.request.urlopen(url, timeout=30, context=context) as response:
            response.read()
            return response.status, time.time() - start
    except urllib.error.HTTPError as err:
        return err.code, time.time() - start
    except Exception:
        return None, time.time() - start


def run_load(url, duration, concurrency, insecure=False):
    context = ssl._create_unverified_context() if insecure else None
    deadline = time.time() + duration
    results = []

    def worker():
        mine = []
        while time.time() < deadline:
            mine.append(hit(url, context))
        return mine

    started = time.time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        for chunk in [f.result() for f in [pool.submit(worker) for _ in range(concurrency)]]:
            results.extend(chunk)
    return results, time.time() - started


def group_state(asg_client, name):
    group = asg_client.describe_auto_scaling_groups(AutoScalingGroupNames=[name])["AutoScalingGroups"][0]
    in_service = [i for i in group["Instances"] if i["LifecycleState"] == "InService"]
    return len(in_service), group["DesiredCapacity"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--stack-name", default="scalable-web")
    ap.add_argument("--region", default=None)
    ap.add_argument("--base-url", help="use this URL instead of the load balancer from the stack outputs")
    ap.add_argument("--path", default="/burn")
    ap.add_argument("--duration", type=int, default=600, help="seconds (scale out needs a few minutes of load)")
    ap.add_argument("--concurrency", type=int, default=40)
    ap.add_argument("--insecure", action="store_true", help="do not verify TLS certificates (ALB DNS name with an ACM certificate)")
    args = ap.parse_args(argv)

    asg_name, asg = None, None
    base = args.base_url
    if not base:
        import boto3
        session = boto3.Session(region_name=args.region)
        outs = {o["OutputKey"]: o["OutputValue"] for o in
                session.client("cloudformation").describe_stacks(StackName=args.stack_name)["Stacks"][0]["Outputs"]}
        base = base or "http://" + outs["LoadBalancerDnsName"]
        asg_name, asg = outs["AutoScalingGroupName"], session.client("autoscaling")
    url = base.rstrip("/") + args.path

    if asg:
        print("Before:", "%d in service, desired %d" % group_state(asg, asg_name))
    print(f"Sending load to {url} for {args.duration}s with {args.concurrency} workers...")
    results, elapsed = run_load(url, args.duration, args.concurrency, args.insecure)
    print("Result:", summarize(results, elapsed))
    if asg:
        print("After: ", "%d in service, desired %d" % group_state(asg, asg_name))
        print("Scale-out can lag the end of the test by a minute or two; watch the dashboard and the group's activity history.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
