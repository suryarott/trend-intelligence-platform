# Automatic deploys from GitHub Actions (.github/workflows/deploy.yml -> infra/github_deploy.sh): after CI passes on main, GitHub
# signs in to AWS with its own short-lived OIDC token, so no AWS keys are stored in GitHub. The role can only run shell commands
# through SSM on the app server and read their output: nothing else in the account.

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
  # AWS checks GitHub's certificate itself; these are GitHub's published thumbprints, kept for providers that still require one.
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1", "1c58a3a8518e8759bf075b76b750d4f2df264fcd"]
}

resource "aws_iam_role" "github_deploy" {
  name = "${var.project_name}-${var.environment}-github-deploy"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = aws_iam_openid_connect_provider.github.arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
          # Only workflows running on main of this one repository: a pull request or another branch can't assume it.
          # The repo uses GitHub's immutable subject (owner@ownerId/repo@repoId), so a renamed or re-created repo can't match.
          # Check it with: gh api repos/<owner>/<repo>/actions/oidc/customization/sub
          "token.actions.githubusercontent.com:sub" = "repo:suryarott@23504358/trend-intelligence-platform@1349116005:ref:refs/heads/main"
        }
      }
    }]
  })

  tags = {
    Project     = var.project_name
    Environment = var.environment
  }
}

resource "aws_iam_role_policy" "github_deploy" {
  name = "ssm-deploy-app-server"
  role = aws_iam_role.github_deploy.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "RunShellOnTheAppServerOnly"
        Effect = "Allow"
        Action = "ssm:SendCommand"
        Resource = [
          aws_instance.app.arn,
          "arn:aws:ssm:${var.aws_region}::document/AWS-RunShellScript",
        ]
      },
      {
        # GetCommandInvocation has no resource-level permissions in IAM, so it can't be narrowed further. It only reads output.
        Sid      = "ReadCommandOutput"
        Effect   = "Allow"
        Action   = "ssm:GetCommandInvocation"
        Resource = "*"
      },
    ]
  })
}
