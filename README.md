# Scalable Web Application with ALB and Auto Scaling

A production-style web application on EC2, built as one CloudFormation template. A VPC with public, private app and private data subnets across two Availability Zones holds an Application Load Balancer (protected by AWS WAF), an Auto Scaling group of web servers that scales on CPU, and a Multi-AZ RDS MySQL database. CloudFront serves static files from a private S3 bucket, Route 53 points a name at the load balancer and checks its health, Session Manager replaces the bastion host, and a CloudWatch dashboard with alarms feeds an SNS topic.

All compute runs in private subnets. Nothing has a public IP except the load balancer and the NAT gateways.

![Solution architecture](architecture/architecture.png)

*Editable source: [`architecture/architecture.drawio`](architecture/architecture.drawio) (open it at [app.diagrams.net](https://app.diagrams.net)). Vector copy: [`architecture.svg`](architecture/architecture.svg). Regenerate both with `python3 architecture/generate_diagram.py`.*

## Table of contents

1. [How it works](#how-it-works)
2. [AWS services and why each one is used](#aws-services-and-why-each-one-is-used)
3. [Network design](#network-design)
4. [Security](#security)
5. [Scaling and availability](#scaling-and-availability)
6. [Design decisions](#design-decisions)
7. [Repository structure](#repository-structure)
8. [Deploy](#deploy)
9. [Try it](#try-it)
10. [Configuration](#configuration)
11. [Cost](#cost)
12. [Tests](#tests)
13. [Status of this project](#status-of-this-project)
14. [Clean up](#clean-up)
15. [Learning outcomes](#learning-outcomes)
16. [Limitations and next steps](#limitations-and-next-steps)

## How it works

The numbers match the badges in the diagram.

| # | Step |
|---|------|
| 1 | Users look up the application name in **Route 53**. An alias record points to the load balancer, and a health check watches `/health`. |
| 2 | Static files (CSS, images) come from **CloudFront**, which caches them at the edge. The origin is a private **S3** bucket that only this distribution can read (origin access control). |
| 3 | Dynamic requests enter the VPC through the **internet gateway** and reach the **Application Load Balancer** in the public subnets. **AWS WAF** filters them first. |
| 4 | **Listener rules** answer `/status` and block `/admin`. Everything else is forwarded to the **target group**, which health-checks `/health` on each web server. |
| 5 | The web servers, in an **Auto Scaling group** in the private app subnets, query the **RDS MySQL** database in the private data subnets. Multi-AZ keeps a synchronous standby in the other zone. |
| 6 | Web servers reach the internet (patches, AWS APIs) through the **NAT gateway** in their own Availability Zone. |
| 7 | Administrators open shells with **Systems Manager Session Manager**. There is no bastion host and no SSH. |
| 8 | **CloudWatch** collects metrics, drives the scaling alarms and the dashboard, and sends alarm notifications through **SNS**. |

## AWS services and why each one is used

| Service | Role | Key configuration |
|---|---|---|
| **VPC** | Isolated network | /16 with six /24 subnets, three tiers across two AZs |
| **Internet gateway, NAT gateways** | Ingress for the ALB, outbound access for private servers | One NAT gateway per AZ so an AZ failure does not cut egress for the other |
| **Security groups and network ACLs** | Layered traffic control | Security group chain internet, ALB, web, database; NACLs per tier |
| **EC2 and Auto Scaling group** | Web servers that grow and shrink | Launch template, 2 to 6 instances, ELB health checks, rolling updates |
| **Scaling policies** | React to load | Target tracking (CPU 50%) and step scaling (above 70%) |
| **Application Load Balancer** | Layer 7 routing | HTTP and optional HTTPS listeners, path-based rules, health-checked target group |
| **AWS WAF** | Block common attacks | Managed rule groups and a per-IP rate limit on the ALB |
| **CloudFront and S3** | Cache static assets near users | Private bucket, origin access control, HTTPS only |
| **RDS MySQL Multi-AZ** | Database with automatic failover | Encrypted, private, password managed in Secrets Manager |
| **Route 53** | Name for the application, health check | Optional alias record, HTTP health check on `/health` |
| **Systems Manager** | Access without a bastion | Instance role with `AmazonSSMManagedInstanceCore`, access policy limited by tag |
| **CloudWatch and SNS** | Visibility and notification | Dashboard, five alarms, optional e-mail subscription |

## Network design

| Tier | Subnets (default) | Holds | Route to the internet |
|---|---|---|---|
| Public | 10.0.1.0/24 (AZ a), 10.0.2.0/24 (AZ b) | ALB, NAT gateways | Internet gateway |
| Private app | 10.0.11.0/24, 10.0.12.0/24 | Web servers | NAT gateway of the same AZ |
| Private data | 10.0.21.0/24, 10.0.22.0/24 | Database | None |

The subnets are carved from `VpcCidr` with `Fn::Cidr`, so changing the VPC range (it must be a /16) moves all of them. Each private app subnet has its own route table that points to the NAT gateway in the same zone. The data subnets share one route table with no default route.

## Security

Seven layers, from outside in: WAF, ALB listener rules, network ACLs, security groups, instance hardening (IMDSv2, encrypted disks, no SSH), secrets in Secrets Manager, and encryption in transit and at rest. The details, the ACL table and the limits of WAF are in [`docs/security.md`](docs/security.md).

## Scaling and availability

* **Target tracking** keeps average CPU near 50% and also scales in.
* **Step scaling** adds 1 instance while CPU is 70-85% and 2 above 85%, so a sharp spike gets a stronger response.
* Instances are spread across both zones. If an instance or zone fails, the ALB stops routing to it and the group replaces it. If the database primary fails, RDS promotes the standby.

How the policies interact, the failure table and how to test each failure are in [`docs/scaling-and-availability.md`](docs/scaling-and-availability.md).

## Design decisions

* **CloudFront serves static files only.** It uses S3 as its origin and is reached on its own `cloudfront.net` name. Dynamic traffic goes straight to the ALB through the Route 53 alias. That keeps the two paths simple and follows the brief (alias to the ALB, CloudFront for static assets). Putting CloudFront in front of the ALB as well needs an extra origin and, for a custom domain, a certificate in `us-east-1`.
* **The database password is generated by RDS** (`ManageMasterUserPassword`) and stored in Secrets Manager. The template never sees it. The instance role may read only that secret.
* **HTTPS is optional** because it needs a certificate that belongs to you. Give `CertificateArn` to get an HTTPS listener and an HTTP to HTTPS redirect.
* **A NAT gateway per zone** costs more than one shared gateway but removes a cross-zone dependency.
* **The demo application is tiny.** A Python standard-library server shows which instance and zone answered, serves `/health`, checks the database at `/db`, and, if you turn it on, burns CPU at `/burn`. It exists to make the infrastructure observable, not to be a product.
* **Plain CloudFormation, one file.** No SAM, CDK or nested stacks, so it can be read top to bottom.

## Repository structure

```text
.
├── template.yaml                 The whole stack (about 40 KB)
├── static/style.css              Static asset served through CloudFront
├── scripts/
│   ├── deploy.sh                 Deploy the stack and upload the static files
│   ├── upload_static.sh          Sync static/ to S3 and invalidate the CDN cache
│   ├── verify_deployment.py      Check HTTP rules, AZ spread, target health, Multi-AZ
│   ├── load_test.py              Generate CPU load to trigger scaling
│   └── cleanup.sh                Empty the bucket and delete the stack
├── tests/                        Static template tests and script tests (no AWS needed)
├── docs/
│   ├── security.md               Layers, ACLs, WAF limits, Session Manager
│   ├── scaling-and-availability.md   Policies, failure behaviour, how to test
│   └── operations.md             Day-to-day tasks, alarms, troubleshooting
├── architecture/                 Diagram (draw.io, SVG, PNG) and its generator
└── .github/workflows/ci.yml      Tests and cfn-lint
```

## Deploy

Prerequisites: an AWS account, the AWS CLI configured, Python 3.10+ for the scripts. Optional: the [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html).

```bash
export AWS_REGION=us-east-1
./scripts/deploy.sh AlarmEmail=you@example.com
```

The first deployment takes 15 to 25 minutes, mostly the Multi-AZ database. The script then uploads `static/` and prints the stack outputs, including `AppUrl`. Open it: the page shows which instance and Availability Zone served you, and reload a few times to see the load balancer alternate.

With your own domain and certificate:

```bash
./scripts/deploy.sh DomainName=app.example.com HostedZoneId=Z0123456789 CertificateArn=arn:aws:acm:us-east-1:123456789012:certificate/...
```

The certificate must be in the same Region as the load balancer and cover the domain name.

## Try it

```bash
python3 scripts/verify_deployment.py          # listener rules, health, database, Multi-AZ, AZ spread
./scripts/deploy.sh EnableLoadEndpoint=true   # turns on /burn for the load test
python3 scripts/load_test.py --duration 600   # watch instances being added on the dashboard
```

Expected results of `verify_deployment.py`:

| Request | Expected |
|---|---|
| `/health` | 200 `ok` (answered by a web server) |
| `/status` | 200 `ok` (answered by the ALB listener rule) |
| `/admin`, `/admin/settings` | 403 `Forbidden` (blocked by the listener rule) |
| `/` | 200, page with the instance and zone |
| `/db` | 200 `database: ok` |
| any other path | 404 |

It also checks that instances run in two zones, all targets are healthy, and the database is Multi-AZ, available and not public. Turn `EnableLoadEndpoint` back to `false` when you finish.

## Configuration

| Parameter | Default | Meaning |
|---|---|---|
| `ProjectName` | `scalable-web` | Name prefix and the `Project` tag that scopes Session Manager access |
| `VpcCidr` | `10.0.0.0/16` | Must be a /16 |
| `DomainName`, `HostedZoneId` | empty | Optional Route 53 alias to the ALB (both needed) |
| `CertificateArn` | empty | Optional ACM certificate; enables HTTPS and the redirect |
| `AlarmEmail` | empty | Optional alarm subscriber (confirm the e-mail) |
| `InstanceType` | `t3.micro` | Web server size |
| `MinSize` / `DesiredCapacity` / `MaxSize` | 2 / 2 / 6 | Group size; at least 2 for two zones |
| `CpuTargetValue` | 50 | Target tracking CPU percentage |
| `StepScalingCpuThreshold` | 70 | CPU percentage that starts step scaling |
| `EnableLoadEndpoint` | `false` | Turns on `/burn` for load testing |
| `DbInstanceClass`, `DbEngineVersion`, `DbAllocatedStorage`, `DbName`, `DbUsername` | `db.t3.micro`, `8.0`, 20, `appdb`, `dbadmin` | Database settings |
| `WafRateLimit` | 2000 | Requests per 5 minutes per IP before WAF blocks |

## Cost

Costs run by the hour from creation, whether or not anyone uses the site. Approximate us-east-1 list prices (check the pricing pages):

| Item | Approx. per hour |
|---|---|
| 2 NAT gateways (plus data processing) | $0.09 |
| Application Load Balancer | $0.03 |
| 2 web servers (t3.micro) | $0.02 |
| RDS Multi-AZ db.t3.micro with 20 GB gp3 | $0.04 |
| WAF (web ACL and five rules) | $0.02 |
| Route 53 health check, CloudFront, S3, CloudWatch | under $0.01 |
| **Total** | **about $0.20 (roughly $5 per day, $145 per month)** |

The NAT gateways are the largest item. A load test adds instances and, on t3, possible CPU credit charges. **Delete the stack when you are done** (`./scripts/cleanup.sh`).

## Tests

```bash
pip install -r requirements-dev.txt
python3 -m pytest
```

The tests need no AWS account. They check that the template is internally consistent and that the design holds: two zones in every tier, private app and data subnets, one NAT gateway per zone and per-zone routes, no internet route for the data tier, only the ALB open to the internet, the security group chain, no SSH, IMDSv2, WAF rule groups and association, target tracking and step scaling settings, Multi-AZ encrypted database with a managed password, private S3 bucket with origin access control, alarms wired to SNS, a valid dashboard, and that the demo application compiles. The script tests cover the percentile and summary maths, AZ counting and the HTTP expectation logic. CI also runs `cfn-lint`.

## Status of this project

Be aware of what has and has not been verified:

* The static and unit tests pass.
* The template has **not been deployed** to a real account from this repository's authoring environment, and `cfn-lint` was not available there. CI runs `cfn-lint`; fix anything it reports. Properties that are easy to get slightly wrong without a deployment include the WAF rule definitions, the dashboard JSON and the launch template user data.
* The scripts that call AWS (`verify_deployment.py`, `load_test.py`, `deploy.sh`) have not been run against a live stack. Their logic that does not need AWS is tested.
* The `.drawio` file uses AWS icon shapes that were not opened in draw.io. The SVG and PNG are the verified renderings.

If a deployment fails, open an issue with the CloudFormation event that failed.

## Clean up

```bash
./scripts/cleanup.sh
```

It empties the bucket, deletes the stack and waits. The database is deleted without a final snapshot (`DeletionPolicy: Delete`), which is right for a lab and wrong for real data.

## Learning outcomes

* Design a VPC with public, private app and private data tiers, correct route tables and a NAT gateway per zone.
* Build a highly available architecture across two Availability Zones.
* Configure ALB listeners, path-based rules and target group health checks.
* Use Auto Scaling with target tracking and step scaling, and see how they interact.
* Secure an application with WAF, security groups, network ACLs and private subnets.
* Use Systems Manager Session Manager instead of a bastion host.
* Serve static assets through CloudFront from a private S3 bucket.
* Run a Multi-AZ database with a managed secret and test failover.

## Limitations and next steps

* One Region. Add Route 53 failover routing to a second Region for disaster recovery.
* No ALB, WAF or VPC flow logs. Add log buckets and retention before production.
* The demo application has no real data model. Replace the user data with your own artifact, ideally a baked AMI or a deployment through CodeDeploy.
* Add VPC endpoints for Systems Manager and Secrets Manager to keep that traffic off the NAT gateways.
* Add a scheduled scaling action for known traffic patterns.
* Move to infrastructure pipelines: lint and test on pull requests (already in CI) and deploy with change sets.

## License

MIT, see [LICENSE](LICENSE).
