<%inherit file="notify_base.mako" />


<%def name="content()">
<tr>
  <td style="border-collapse: collapse;">
  <h3 class="text-center" style="padding: 0;margin: 30px 0 0 0;border: none;list-style: none;font-weight: 300;text-align: center;">Admin app login is locked for ${email}</h3>
  </td>
</tr>
<tr>
  <td style="border-collapse: collapse;">
    The admin app has had ${failed_login_counts} failed logins with the email ${email} within ${window_minutes} minutes.
    Logins with this email are refused until ${locked_until}.

    <br />
    <ul>
        <li>Last failed login from IP: ${ip}</li>
    </ul>

  </td>
</tr>
</%def>
