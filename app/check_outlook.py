"""Read-only Outlook diagnostic; no tokens, calendar contents or sign-in URLs printed."""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import requests
from jarvis_calendar import OutlookCalendar, SCOPES, load_config


def safe_message(value, token=''):
    text = str(value).replace(token, '[token removed]') if token else str(value)
    text = re.sub(r'https?://\S+', '[URL removed]', text)
    text = re.sub(r'[A-Za-z0-9_.+/-]{80,}', '[long value removed]', text)
    text = re.sub(r'[\w.+-]+@[\w.-]+', '[email removed]', text)
    return text[:400]


def inspect(session, label, url, token='', params=None):
    response = session.get(url, params=params,
        headers={'Authorization':'Bearer '+token} if token else {},
        timeout=15, allow_redirects=False)
    print('\n' + label)
    print('HTTP status:',response.status_code)
    print('Response body length:',len(response.content))
    print('Authentication challenge present:',bool(response.headers.get('WWW-Authenticate')))
    print('Microsoft request ID:',safe_message(response.headers.get('request-id','not supplied'),token))
    try:
        body=response.json()
    except ValueError:
        body={}
    if response.status_code == 200:
        print('Read succeeded. Contents not displayed.')
    elif isinstance(body,dict) and isinstance(body.get('error'),dict):
        print('Microsoft error code:',safe_message(body['error'].get('code','not supplied'),token))
        print('Microsoft explanation:',safe_message(body['error'].get('message','not supplied'),token))
    return response.status_code


def main():
    token=''
    try:
        config=load_config()
        calendar=OutlookCalendar()
        token=calendar._token()
        accounts=[account for account in calendar.auth.get_accounts() if account.get('home_account_id')==config['account_id']]
        fresh=calendar.auth.acquire_token_silent(SCOPES,account=accounts[0],force_refresh=True)
        if not fresh or 'access_token' not in fresh:
            print('Fresh token refresh failed. No token displayed.')
            return
        token=fresh['access_token']
        permissions=[scope.rsplit('/',1)[-1] for scope in str(fresh.get('scope','')).split()]
        print('Fresh refresh: succeeded')
        print('Token type is Bearer:',str(fresh.get('token_type','')).lower()=='bearer')
        print('Calendar permissions returned:',', '.join(scope for scope in permissions if scope.startswith('Calendars.')) or 'not reported')
        session=requests.Session()
        print('Environment proxy configured:',bool(requests.utils.get_environ_proxies('https://graph.microsoft.com')))
        base='https://graph.microsoft.com/v1.0'
        inspect(session,'Unauthenticated control (401 is expected)',base+'/me/calendars')
        inspect(session,'Authenticated calendar list',base+'/me/calendars',token,{'$select':'id,name','$top':'1'})
        inspect(session,'Authenticated default calendar',base+'/me/calendar',token,{'$select':'id,name'})
        zone=ZoneInfo(config.get('timezone','America/New_York'))
        start=datetime.now(zone).replace(hour=0,minute=0,second=0,microsecond=0)
        end=start+timedelta(days=1)
        inspect(session,'Authenticated default calendar events',base+'/me/calendar/calendarView',token,
            {'startDateTime':start.isoformat(),'endDateTime':end.isoformat(),'$select':'id,start,end','$top':'1'})
        print('\nNo access tokens, account identifiers or calendar contents displayed.')
    except Exception as error:
        print('Diagnostic could not run:',safe_message(error,token))


if __name__=='__main__':
    main()
