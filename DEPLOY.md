# Deploying Cloud Optimizer

Cloud Optimizer runs inside your own AWS account and scans that same account. These are the steps we used to deploy it.

## What you need

- An AWS account and CLI credentials for it (`aws sts get-caller-identity` should show the right account)
- Terraform 1.15.8+
- Docker
- [uv](https://docs.astral.sh/uv/) for running the app and tests locally

Everything goes in `us-east-1` by default. Change `aws_region` in `infra/terraform.tfvars` if you need another region.

## Deploy

```bash
cd infra
cp terraform.tfvars.example terraform.tfvars   # optional, defaults are fine
terraform init
terraform apply
```

That's it. Terraform builds the Docker image, pushes it to ECR, and starts the app. When it finishes it prints `app_url`, something like `https://d1234abcd.cloudfront.net`.

Terraform state is kept locally in `infra/terraform.tfstate`. Only one person should run `apply` against the same account. See `backend.tf.example` if you want shared state in S3.

## Giving people access

Nobody can sign in until you add them. Logins are handled by Cognito, which Terraform created:

```bash
POOL=$(terraform output -raw cognito_user_pool_id)
aws cognito-idp admin-create-user --user-pool-id $POOL --username someone@company.com
```

They get an email with a temporary password, sign in at `app_url`, and pick a new password. To remove someone:

```bash
aws cognito-idp admin-disable-user --user-pool-id $POOL --username someone@company.com
```

Anyone who can sign in can use everything, including stopping instances and applying S3 rules.

The app checks Cognito on each signed-in request. Disabling or deleting a user blocks their existing app sessions as well as new sign-ins. A password reset or re-enabling an account requires a fresh sign-in. If the app cannot check Cognito, it denies access. After upgrading from an older version, existing sessions must sign in again.

For a forgotten password, use **Forgot your password?** on Cognito's sign-in page. The user must have a verified email address to receive the recovery code. For administrator-assisted recovery, put `UserPoolId`, `Username`, `Password` and `Permanent: false` in a private JSON file and pass it to `aws cognito-idp admin-set-user-password --cli-input-json file://<private-reset-file>`. The user must change that temporary password at their next sign-in. Keep the file outside Git, restrict it to the administrator, and remove it after use; do not put passwords in shell history or screenshots.

## Scans

The audit Lambda runs every day at 06:00 UTC. It scans EC2, S3, EBS, RDS, Lambda, and load balancers in the deployment region, pulls the last 30 days of spending from Cost Explorer, and checks for spending spikes. It never changes resources by itself.

Run one now instead of waiting:

```bash
aws lambda invoke --function-name cloud-optimizer-dev-audit --payload '{}' --cli-binary-format raw-in-base64-out out.json && cat out.json
```

Reloading the dashboard only shows saved results. It doesn't start a scan.

Logs are in CloudWatch under `/aws/lambda/cloud-optimizer-dev-audit` (audit) and `/ecs/cloud-optimizer-dev` (app). A scan shows `partial` when part of it failed (the error list says what) and the status page shows overdue if there's been no scan in 26 hours.

What the scan can and can't tell you:

- EC2 needs 7 days of CPU metrics before it can flag an idle instance. New instances show "not enough data".
- S3 storage metrics only update about once a day, so new buckets take a day to show up properly.
- The last day or two of Cost Explorer data is an estimate and can change.
- Savings are estimates of what you could save, not money already saved. S3 has no dollar estimate yet.

## Updating the app

Run `terraform apply` again. It rebuilds the image only if the app code changed, and redeploys.

## Verify the test deployment

Run these in the `infra` folder used to deploy the stack. Use the URL and region from those outputs.

```bash
terraform output -raw app_url
terraform output -raw aws_region
```

1. Record the running ECS image tag. Open the dashboard and sign in with an admin-created test account. On **Deployment status**, confirm the deployment account and region.
2. After the next scheduled audit, match the scan ID and UTC time from the Lambda logs to the latest scan in `/api/scans/`. Check the scan status on the dashboard and open an EC2 and an S3 finding. A manual audit can help with setup. Use the scheduled run for this check.
3. Use the team's designated test instance and bucket. Review and confirm an EC2 stop, then start it again. Review the S3 cleanup and tiering changes separately and compare the saved lifecycle configuration with the previous rules. Check **Activity** for the requester, target and outcome of each confirmed request. The saved S3 rule confirms configuration and S3 handles eligible objects and uploads later.
4. Check the filters and request details using the keyboard and a narrow browser. Sign out and verify that opening Activity prompts for sign-in.

Keep the scan ID, running image tag, action outcomes and reporting dates with the deployment evidence. [Deployment acceptance issue](https://github.com/itssduy/Cloud-Optimizer/issues/30)

### Reproduce the remaining acceptance cases

Run the automated cases from the repository root with the app's development dependencies installed:

```bash
DJANGO_SECRET_KEY=test python app/manage.py test cloud_optimizer
PYTHONPATH=lambda:lambda/audit python -m unittest discover -s lambda/tests
```

The automated suites use Moto and controlled inputs. They cover signed-out/disabled access, token and CSRF rejection, failed/partial/stale scans, missing metrics/history, spending spikes, stale/repeated actions and scoped S3 rules. They do not replace the live deployment and AWS read-back checks above.

For a live permission failure, use a disposable bucket and temporarily deny the app role `s3:PutLifecycleConfiguration` on that bucket. Confirm that the reviewed request records an access denial and preserves existing rules, then remove the temporary deny. Use a bucket in another region to check that the app rejects it. Disable a disposable Cognito user after signing in: reads and actions must return 401, and enabling the account again must require a fresh sign-in. Repeat with an administrator-issued temporary password to check recovery and old-session rejection.

Do not create unnecessary AWS spend to force an anomaly or a large S3 candidate. A clearly labeled controlled example can exercise the anomaly display and tiering rule workflow. Keep simulated billing outside the real deployment's cost records. For a tiering workflow fixture, use only disposable objects above S3's size threshold, a reviewed prefix/size filter, and an explicit description that this is a test proposal rather than a naturally detected CloudWatch finding. Check the real S3 configuration, preserved rules, encryption and public-access settings afterward. The normal scanner still requires its full storage evidence and configured thresholds.

Record which cases used real AWS evidence and which used controlled inputs. Saving a lifecycle rule is not proof of completed transitions or achieved savings. Delete disposable cloud resources and source fixtures when finished, restore the daily schedule, and retain the actual request history and private verification results.

### Compare one billing period

1. In Cost Explorer, choose seven complete UTC billing days within the last 30 days. Select the deployment's linked account, **Daily** granularity, **Unblended cost**, and **Service** grouping. Use all charge types for that account. Export the report as CSV. [AWS CSV export instructions](https://docs.aws.amazon.com/cost-management/latest/userguide/ce-download-csv.html)
2. In the signed-in dashboard, open `/spending/?days=7&day=YYYY-MM-DD` with the last day of that period. Use `/api/costs/` to check the saved daily service amounts and billing fetch time. Compare those amounts with the export and then with the Spending summary, daily table and service totals. The audit rounds each day's service amount to cents before summing.
3. Record the dates, currency, fetch time, and any differences. For estimated days, compare after the next billing refresh if the source figures have changed. [Spending acceptance issue](https://github.com/itssduy/Cloud-Optimizer/issues/34)

## Backups

DynamoDB point-in-time recovery is on, so the table can be restored to any second in the last 35 days. To restore into a new table:

```bash
aws dynamodb restore-table-to-point-in-time \
  --source-table-name cloud-optimizer-dev \
  --target-table-name cloud-optimizer-dev-restored \
  --restore-date-time 2026-11-19T20:00:00Z
```

Then point the app and Lambda at the restored table (change the table name in Terraform, or swap the data back), and delete whichever table you don't need.

## Permissions

- The app can read/write its own DynamoDB table, describe/start/stop EC2 instances, read/update S3 lifecycle rules, and check account status in its own Cognito user pool.
- The audit Lambda is read-only on EC2, EBS, RDS, Lambda, load balancers, CloudWatch, S3, and Cost Explorer, plus its own table.
- Both are limited to the account they're deployed in.

## Known limits

- The app is public on its CloudFront URL. Only people added to Cognito can sign in, but anyone can see the sign-in page.
- One account and one region per deployment.
- Actions (stop, start, lifecycle rules) are only for EC2 and S3. RDS, EBS, Lambda, and load balancer findings are recommendations only.
- Aurora databases aren't checked yet.

## Cleanup

```bash
cd infra
terraform destroy
```

This deletes everything Cloud Optimizer created, including the table with all its data and the ECR images. It doesn't touch the instances and buckets it was scanning.

Lifecycle rules applied through the app stay on those buckets after cleanup. They're named `cloud-optimizer-*` if you want to remove them by hand.

To just pause scans without deleting anything, set `enable_audit_schedule = false` in `terraform.tfvars` and run `terraform apply`. Setting `app_desired_count = 0` stops the app. The load balancer still costs about $17/month until you destroy it.
