import pathlib
s=pathlib.Path(__file__).parent / 'src'
html=f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover,user-scalable=no">
<title>DEMql · Poke the Jellyfishology</title>
<style>
{(s/'style.css').read_text()}</style>
</head>
<body>
{(s/'body.html').read_text()}
<script>
{(s/'engine.js').read_text()}
</script>
<script>
{(s/'game.js').read_text()}
</script>
</body>
</html>
'''
(pathlib.Path(__file__).parent / 'index.html').write_text(html)
print(len(html),'bytes')
