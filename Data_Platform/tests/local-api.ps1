function New-Member($name,$role) {
    $token = docker compose run --rm --no-deps -T migrate python -m app.identity --org $org --name $name --role $role
    if ($LASTEXITCODE) { throw 'Provisioning failed' }
    return @{Authorization = "Bearer $token"}
}
function Request($method,$path,$headers,$body=$null,$status=200) {
    $argsMap = @{Method=$method; Uri="$BaseUrl/v1/$path"; Headers=$headers; SkipHttpErrorCheck=$true}
    if ($null -ne $body) { $argsMap.Body = $body | ConvertTo-Json -Depth 12; $argsMap.ContentType = 'application/json; charset=utf-8' }
    $response = Invoke-WebRequest @argsMap
    if ($response.StatusCode -ne $status) { throw "$method $path expected $status got $($response.StatusCode)" }
    return $response.Content | ConvertFrom-Json
}
