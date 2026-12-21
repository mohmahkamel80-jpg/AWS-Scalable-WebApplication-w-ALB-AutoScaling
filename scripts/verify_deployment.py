#!/usr/bin/env python3
"""Check a deployed stack against the design: HTTP behaviour, listener rules, AZ spread, target health, Multi-AZ RDS.

  python3 scripts/verify_deployment.py --stack-name scalable-web --region us-east-1
  python3 scripts/verify_deployment.py --base-url https://app.example.com
"""
import argparse
import ssl
import sys
import urllib.error
import urllib.request

# (path, expected status, text that must appear in the body or None, why)
HTTP_CHECKS = [
    ("/health", 200, "ok", "target group health check path answers"),
    ("/status", 200, "ok", "ALB listener rule answers without touching the servers"),
    ("/admin", 403, "Forbidden", "listener rule blocks /admin"),
    ("/admin/settings", 403, "Forbidden", "listener rule blocks /admin/*"),
    ("/", 200, "Scalable web application", "the application page is served"),
    ("/db", 200, "database: ok", "web servers reach the Multi-AZ database"),
    ("/does-not-exist", 404, None, "unknown paths are a 404 from the application"),
]


def az_spread(instances):
    """instances: list of dicts with AvailabilityZone and LifecycleState. Counts in-service instances per AZ."""
    counts = {}
    for item in instances:
        if item.get("LifecycleState") == "InService":
            counts[item["AvailabilityZone"]] = counts.get(item["AvailabilityZone"], 0) + 1
    return counts


def run_http_checks(fetch):
    """fetch(path) -> (status, body). Returns a list of (description, passed, detail)."""
    results = []
    for path, status, text, why in HTTP_CHECKS:
        try:
            got_status, body = fetch(path)
        except Exception as exc:  # network failure
            results.append((f"GET {path}: {why}", False, f"request failed: {type(exc).__name__}"))
            continue
        passed = got_status == status and (text is None or text in body)
        results.append((f"GET {path}: {why}", passed, f"status {got_status}"))
    return results


def make_fetch(base, insecure):
    context = ssl._create_unverified_context() if insecure else None

    def fetch(path):
        try:
            with urllib.request.urlopen(base.rstrip("/") + path, timeout=20, context=context) as r:
                return r.status, r.read().decode(errors="replace")
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode(errors="replace")

    return fetch


def aws_checks(session, outputs):
    results = []
    asg = session.client("autoscaling").describe_auto_scaling_groups(
        AutoScalingGroupNames=[outputs["AutoScalingGroupName"]])["AutoScalingGroups"][0]
    spread = az_spread(asg["Instances"])
    results.append(("Auto Scaling group has instances in two Availability Zones", len(spread) >= 2, str(spread)))
    health = session.client("elbv2").describe_target_health(TargetGroupArn=outputs["TargetGroupArn"])
    states = [d["TargetHealth"]["State"] for d in health["TargetHealthDescriptions"]]
    results.append(("every registered target is healthy", bool(states) and all(s == "healthy" for s in states), str(states)))
    endpoint = outputs["DatabaseEndpoint"]
    rds = session.client("rds")
    db = next(d for d in rds.describe_db_instances()["DBInstances"] if d["Endpoint"]["Address"] == endpoint)
    results.append(("database is Multi-AZ and available", db["MultiAZ"] and db["DBInstanceStatus"] == "available",
                    f"MultiAZ={db['MultiAZ']}, status={db['DBInstanceStatus']}"))
    results.append(("database is not publicly accessible", not db["PubliclyAccessible"], str(db["PubliclyAccessible"])))
    return results


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--stack-name", default="scalable-web")
    ap.add_argument("--region", default=None)
    ap.add_argument("--base-url", help="URL to test instead of the load balancer DNS name")
    ap.add_argument("--insecure", action="store_true", help="skip TLS verification (ALB DNS name with an ACM certificate)")
    ap.add_argument("--skip-aws", action="store_true", help="only run the HTTP checks")
    args = ap.parse_args(argv)

    session, outputs = None, {}
    if not (args.base_url and args.skip_aws):
        import boto3
        session = boto3.Session(region_name=args.region)
        stack = session.client("cloudformation").describe_stacks(StackName=args.stack_name)["Stacks"][0]
        outputs = {o["OutputKey"]: o["OutputValue"] for o in stack["Outputs"]}
    base = args.base_url or "http://" + outputs["LoadBalancerDnsName"]

    results = run_http_checks(make_fetch(base, args.insecure))
    if session and not args.skip_aws:
        results += aws_checks(session, outputs)

    failed = 0
    for description, passed, detail in results:
        failed += not passed
        print(f"[{'PASS' if passed else 'FAIL'}] {description} ({detail})")
    print("\nAll checks passed." if not failed else f"\n{failed} check(s) failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
