# Operations and troubleshooting

## Day-to-day

| Task | How |
|---|---|
| Open a shell on an instance | `aws ssm start-session --target <instance-id>` (needs the Session Manager plugin for the AWS CLI and the `SessionAccessPolicy` from the stack outputs) |
| List instances | `aws ec2 describe-instances --filters Name=tag:Project,Values=scalable-web Name=instance-state-name,Values=running --query 'Reservations[].Instances[].[InstanceId,Placement.AvailabilityZone]' --output table` |
| Application log on an instance | `sudo journalctl -u web.service` and `/var/log/cloud-init-output.log` for the bootstrap |
| Update the static files | Edit `static/`, then `./scripts/upload_static.sh` |
| Change the application | Edit the user data in the launch template section of `template.yaml` and update the stack. The Auto Scaling group replaces instances one at a time. |
| Look at everything | CloudWatch dashboard `<ProjectName>-dashboard` |
| Check the design | `python3 scripts/verify_deployment.py` |

## Alarms

All alarms publish to the SNS topic in the `AlarmTopicArn` output. Confirm the e-mail subscription once, or nothing is delivered.

| Alarm | Means | First checks |
|---|---|---|
| `*-unhealthy-hosts` | A target fails `/health` | Target group health details in the console, `journalctl -u web.service` |
| `*-target-5xx` | Web servers return server errors | Application logs, database status |
| `*-asg-cpu-high-step` | CPU above the step threshold (also scales out) | Dashboard, group activity history, whether `MaxSize` is reached |
| `*-db-cpu-high` | Database CPU high | RDS error log (exported to CloudWatch Logs); the slow query log stays empty until you enable `slow_query_log` in a parameter group; instance class |
| `*-db-storage-low` | Less than 2 GB free | Increase `DbAllocatedStorage` |

Route 53 health check metrics are published only in `us-east-1`, so this template does not alarm on them. Create that alarm in `us-east-1` if you need it.

## Troubleshooting

| Symptom | Likely cause | What to check |
|---|---|---|
| Stack creation takes 20+ minutes | The Multi-AZ database | Normal. Web servers start after it because they read its endpoint |
| `/status` works, `/` returns 502 or 503 | No healthy targets yet | Target group health, instance bootstrap log. New instances need up to a few minutes (grace period 300 s) |
| Targets stay unhealthy | Bootstrap failed, or security group | `cloud-init-output.log`; web group must allow port 80 from the ALB group (`WebFromAlb`) |
| `/db` shows `database: unavailable` | Secret, route or security group | Instance role can read the secret; `DbFromWeb` exists; database is `available`; `journalctl -u web.service` prints the error type |
| Instances never appear in Session Manager | No path to the Systems Manager API | NAT gateway route in the app route table; web group egress 443; instance profile |
| Static page has no styling | Files not uploaded, or cache | Run `./scripts/upload_static.sh`; open the CloudFront URL directly |
| HTTPS gives a certificate warning on the ALB DNS name | The certificate is for your domain, not the ALB name | Use your `DomainName`, or pass `--insecure` to the scripts for testing |
| Update fails on the Route 53 record | The name already exists in the zone | Delete or rename the existing record |
| Stack deletion fails on the bucket | Not empty | `./scripts/cleanup.sh` empties it first |
| Requests blocked unexpectedly | WAF rate limit or managed rule | WAF console, sampled requests; raise `WafRateLimit` or set a rule to count mode |

## Clean up

```bash
./scripts/cleanup.sh
```

It empties the assets bucket, deletes the stack and waits. Deleting the database takes several minutes. Check afterwards for leftover CloudWatch log groups of the database logs.
