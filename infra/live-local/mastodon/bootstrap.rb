# Harness only: create a confirmed Owner account and an admin access token with the scopes the bridge uses,
# then print the token. Run with: bin/rails runner /bootstrap.rb
user = User.find_by(email: "admin@localhost")
unless user
  account = Account.find_local("agoraadmin") || Account.create!(username: "agoraadmin")
  user = User.new(email: "admin@localhost", password: SecureRandom.hex(24), account: account,
                  agreement: true, confirmed_at: Time.now.utc, approved: true,
                  role: UserRole.find_by(name: "Owner"))
  user.save!(validate: false)  # skips the e-mail MX lookup, which cannot pass for @localhost
end
user.update_columns(approved: true, confirmed_at: user.confirmed_at || Time.now.utc)
app = Doorkeeper::Application.find_or_create_by!(name: "Agora bridge (harness)") do |a|
  a.redirect_uri = "urn:ietf:wg:oauth:2.0:oob"
  a.scopes = "read write follow push admin:read admin:write"
end
tok = Doorkeeper::AccessToken.create!(application: app, resource_owner_id: user.id,
                                      scopes: "read write follow push admin:read admin:write")
puts "ADMIN_TOKEN=#{tok.token}"
app_tok = Doorkeeper::AccessToken.create!(application: app, resource_owner_id: nil, scopes: "read write follow")
puts "APP_TOKEN=#{app_tok.token}"

# Test people, as if they had signed in through Keycloak (accounts made by Mastodon itself on first SSO login)
# and granted Agora a user token. Printed as PEOPLE=id:token,id:token,...
people = (1..4).map do |i|
  name = "tester#{i}"
  acct = Account.find_local(name) || Account.create!(username: name, display_name: "Tester #{i}")
  u = acct.user || User.new(email: "#{name}@localhost", password: SecureRandom.hex(24), account: acct,
                            agreement: true, confirmed_at: Time.now.utc, approved: true).tap { |x| x.save!(validate: false) }
  u.update_columns(approved: true, confirmed_at: u.confirmed_at || Time.now.utc)  # callbacks reset approval
  t = Doorkeeper::AccessToken.create!(application: app, resource_owner_id: u.id, scopes: "read write follow push")
  "#{acct.id}:#{t.token}"
end
puts "PEOPLE=#{people.join(',')}"

# Agora's OAuth app for linking members' feed accounts (LIVE-002): what the operator registers once in production
# (AGORA_MASTODON_OAUTH_CLIENT_ID/SECRET). Redirect URI = the API default {public_base_url}/v1/account/feed/callback.
agora = Doorkeeper::Application.find_or_create_by!(name: "Agora (harness)") do |a|
  a.redirect_uri = ENV.fetch("HARNESS_AGORA_REDIRECT_URI", "http://localhost:8000/v1/account/feed/callback")
  a.scopes = "read write"
end
puts "OAUTH_CLIENT_ID=#{agora.uid}"
puts "OAUTH_CLIENT_SECRET=#{agora.secret}"
