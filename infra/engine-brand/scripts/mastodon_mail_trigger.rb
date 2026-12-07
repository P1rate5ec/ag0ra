# Harness only, run with `bin/rails runner` in the feed engine container by mail-check.sh: renders and sends the
# member-facing e-mails through the engine's own mailers and SMTP settings (deliver_now), plus one real notification
# flow (a follow and a mention by another account, delivered by sidekiq).
member = Account.find_local(ENV.fetch('MEMBER')).user
other = Account.find_local('tester1') || Account.create!(username: 'tester1')
{
  'welcome' => -> { UserMailer.welcome(member) },
  'confirmation_instructions' => -> { UserMailer.confirmation_instructions(member, 'token-for-the-brand-check') },
  'reset_password_instructions' => -> { UserMailer.reset_password_instructions(member, 'token-for-the-brand-check') },
  'password_change' => -> { UserMailer.password_change(member) },
  'email_changed' => -> { UserMailer.email_changed(member) },
  'suspicious_sign_in' => -> { UserMailer.suspicious_sign_in(member, '127.0.0.1', 'Mozilla/5.0 Firefox/140.0', Time.now.utc) },
  'two_factor_enabled' => -> { UserMailer.two_factor_enabled(member) },
}.each do |name, mail|
  mail.call.deliver_now
  puts "TRIGGERED #{name}"
rescue => e
  puts "SKIPPED #{name}: #{e.class}: #{e.message[0, 120]}"
end
member.settings['notification_emails.follow'] = true
member.settings['notification_emails.mention'] = true
member.save!(validate: false)
UnfollowService.new.call(other, member.account) if other.following?(member.account)
FollowService.new.call(other, member.account)
puts 'TRIGGERED follow (sidekiq)'
PostStatusService.new.call(other, text: "@#{member.account.username} hello from the brand check", visibility: 'public')
puts 'TRIGGERED mention (sidekiq)'
