# Scaling and availability

## Auto Scaling policies

Two policies work on the same group:

| Policy | Type | Behaviour |
|---|---|---|
| `TargetTrackingPolicy` | Target tracking | Keeps the average CPU of the group near `CpuTargetValue` (50%). It adds instances when CPU is higher and removes them when CPU is lower. AWS creates and manages its CloudWatch alarms. |
| `StepScaleOutPolicy` | Step scaling | Triggered by the alarm `HighCpuStepAlarm` (average CPU above `StepScalingCpuThreshold`, 70%, for 2 minutes). Adds 1 instance while CPU is 70-85%, and 2 instances above 85%. Scale out only. |

Why both: target tracking is the simple steady-state controller and the only one that scales in. The step policy reacts harder to a sharp spike, because it adds more than one instance at a time when the breach is large. Both are capped by `MaxSize` and floored by `MinSize`, and the group uses an instance warm-up of 120 seconds so new instances are not counted before they are ready.

`DesiredCapacity` is in the template as the starting size. After scaling has changed the real value, a stack update that changes it would reset it. Remove the property from the template if you plan to update the stack while the group is scaled.

## Availability

| Failure | What happens |
|---|---|
| An instance fails the ALB health check (`/health`, 3 failures at 15 s intervals) | The ALB stops sending traffic to it. The group uses the ELB health check type, so it terminates and replaces it. |
| An Availability Zone is lost | The ALB and the group keep serving from the other AZ, and the group launches replacements there. Two instances is the minimum for this reason. The other NAT gateway keeps working because each AZ has its own. |
| The primary database fails | RDS Multi-AZ promotes the standby and updates the DNS name of the endpoint, usually within one to two minutes. Applications must reconnect. The `/db` check on the web servers does so on every request. |
| The ALB endpoint stops answering | The Route 53 health check (`HealthCheck`) turns unhealthy. If you use a domain, the alias record evaluates target health. For a real failover target, add a second record with failover routing. |

Instance deployments use a rolling update (`UpdatePolicy` on the group): one instance at a time, always keeping one in service.

## Try it

Deploy with the load endpoint turned on, then generate load:

```bash
./scripts/deploy.sh EnableLoadEndpoint=true AlarmEmail=you@example.com
python3 scripts/load_test.py --duration 600 --concurrency 40
```

`/burn` keeps one CPU core busy for a second. With 40 workers on two t3.micro instances, average CPU rises well above 70% within a couple of minutes, the step alarm fires and instances are added. Watch the dashboard (`<ProjectName>-dashboard` in CloudWatch) and the group's activity history. After the load stops, target tracking removes the extra instances, which takes longer than scaling out (scale-in is deliberately conservative).

Test database failover:

```bash
DB=$(aws cloudformation describe-stacks --stack-name scalable-web --query "Stacks[0].Outputs[?OutputKey=='DatabaseInstanceId'].OutputValue" --output text)
aws rds reboot-db-instance --db-instance-identifier "$DB" --force-failover
python3 scripts/verify_deployment.py     # /db shows "unavailable" for a short time, then "ok" again
```

Test instance replacement by terminating an instance in the console: the group launches a new one.

## Running costs while testing

t3 instances are in unlimited mode by default, so sustained load can add CPU credit charges. Stop the load test when scaling has been shown.
