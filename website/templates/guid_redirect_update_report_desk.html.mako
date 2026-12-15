<%inherit file="notify_base.mako" />


<%def name="content()">
<tr>
  <td style="border-collapse: collapse;">
  <h3 class="text-center" style="padding: 0;margin: 30px 0 0 0;border: none;list-style: none;font-weight: 300;text-align: center;">Guid redirect link update report</h3>
  </td>
</tr>
<tr>
  <td style="border-collapse: collapse;">
    % if batch_error:
    <p>The batch was not processed: ${batch_error}</p>
    % else:
    <p>${succeeded_count} guid(s) updated, ${failed_count} failed.</p>
    % endif

    % if succeeded:
    <h4>Updated</h4>
    <ul>
        % for item in succeeded:
            <li>${item['guid']}: ${item['new_redirect_url'] or 'redirect removed'} (redirect automatically: ${'yes' if item['redirect_automatically'] else 'no'})</li>
        % endfor
    </ul>
    % endif

    % if failed:
    <h4>Failed</h4>
    <ul>
        % for item in failed:
            <li>${item['guid']}: ${item['reason']}</li>
        % endfor
    </ul>
    % endif
  </td>
</tr>
</%def>
