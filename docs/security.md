# Security design

Each layer assumes the one before it can fail. The template builds all of them, and `tests/test_template.py` checks that they stay in place.

| Layer | What it does | Where |
|---|---|---|
| Subnet tiers | Only the load balancer and NAT gateways are in public subnets. Web servers sit in private app subnets, the database in private data subnets with no route to the internet. | `PublicSubnet*`, `AppSubnet*`, `DataSubnet*`, `DataRouteTable` |
| AWS WAF | Managed rule groups (common web exploits, known bad inputs, SQL injection, IP reputation) plus a per-IP rate limit, attached to the ALB. | `WebAcl`, `WebAclAssociation` |
| ALB listener rules | `/admin` and `/admin/*` get a 403 from the load balancer, so they never reach a server. | `BlockAdminRule` |
| Network ACLs | Stateless filters per subnet tier (table below). | `PublicNacl`, `AppNacl`, `DataNacl` |
| Security groups | A chain: internet to ALB (80/443), ALB group to web (80), web group to database (3306). Nothing else is allowed in, and web servers may only go out on 443 and to the database. | `AlbSecurityGroup`, `WebSecurityGroup`, `DbSecurityGroup` |
| Instances | IMDSv2 required, encrypted disks, no key pair, no inbound SSH. Access through Session Manager. | `LaunchTemplate` |
| Secrets | The database password is created and rotated by RDS in Secrets Manager. It is never in the template, the parameters or the user data. The instance role may read only that one secret. | `Database`, `InstanceRole` |
| Encryption | RDS storage and EBS volumes are encrypted. S3 requires TLS. CloudFront redirects to HTTPS. The ALB redirects HTTP to HTTPS when you provide a certificate. | |
| Static assets | The S3 bucket blocks all public access. Only this CloudFront distribution can read it (origin access control). | `AssetsBucket`, `AssetsBucketPolicy` |

## Network ACLs

Network ACLs are stateless, so return traffic has to be allowed explicitly.

| Tier | Inbound | Outbound |
|---|---|---|
| Public | TCP 80 and 443 from anywhere, TCP 1024-65535 from anywhere (replies to NAT gateway requests), everything from the VPC | everything |
| App | everything from the VPC, TCP 1024-65535 from anywhere (replies from the internet through the NAT gateway) | everything |
| Data | TCP 3306 from the two app subnets only | TCP 1024-65535 to the two app subnets only |

Security groups are the main control. The ACLs are a coarse second layer, mainly keeping the data tier unreachable from anything but the app subnets even if a security group were changed by mistake.

## What WAF does and does not cover

The managed rule groups block many attacks from the OWASP Top 10 lists, for example injection attempts, path traversal and known exploit patterns. They are not a complete defense and do not replace secure application code, patching, access control and logging. Start in count mode on a real application to find false positives before relying on blocking (change a rule's `OverrideAction` to `Count`).

## Administrator access without a bastion

There is no bastion host, no SSH key and no inbound port. The SSM agent on each instance opens an outbound connection through the NAT gateway, and people start sessions through the Systems Manager API, authorised by IAM and logged in CloudTrail. The template creates `SessionAccessPolicy`, a managed policy that allows `ssm:StartSession` only on instances tagged with this project. Attach it to the IAM role or user that should have access.

For stricter setups, add VPC interface endpoints for `ssm`, `ssmmessages` and `ec2messages` (and `secretsmanager`) so the traffic stays inside the VPC, and turn on session logging to CloudWatch Logs or S3 in the Session Manager preferences.

## Things this project does not do

* No ALB access logs, VPC flow logs or WAF logging (they need a bucket or log group and a retention decision). Add them before production.
* No GuardDuty, Config or Security Hub. These are account-level services and belong in the account baseline.
* The `/db` page proves the database connection works and returns only `database: ok` or `unavailable`. Remove it from a real application.
* The database deletion policy is `Delete` so that clean-up is complete. Use `Snapshot` or `Retain` and turn on deletion protection for real data.
* HTTPS needs an ACM certificate you provide (`CertificateArn`). Without it the ALB serves plain HTTP only.
