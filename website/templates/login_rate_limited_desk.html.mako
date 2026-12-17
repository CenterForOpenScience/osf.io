<%inherit file="notify_base.mako" />


<%def name="content()">
<tr>
  <td style="border-collapse: collapse;">
  <h3 class="text-center" style="padding: 0;margin: 30px 0 0 0;border: none;list-style: none;font-weight: 300;text-align: center;">${login_view} login is locked for ${email}</h3>
  </td>
</tr>
<tr>
  <td style="border-collapse: collapse;">
    There have been ${failed_login_counts} failed logins for ${email} within ${window_minutes} minutes,
    the last of them at the ${login_view} login.
    Logins with this email are refused for up to ${window_minutes} minutes from now.

    <br />
    <ul>
        <li>Last failed login from IP: ${ip}</li>
    </ul>

  </td>
</tr>
</%def>
