#!/usr/bin/env bash
set -e

api='http://localhost:8000/api/entities'

recipes=$(curl -fsS "$api/recipe")
recipe_code=$(jq -er '.[0].code // error("Список рецептов пуст")' <<< "$recipes")

before=$(curl -fsS "$api/recipe/$recipe_code")
item_code=$(jq -er '.ingredients[0].item // error("В первом рецепте нет ингредиентов")' <<< "$before")

printf 'Список рецептов и состав до удаления\n'
jq . <<< "$recipes"
jq . <<< "$before"

printf '\nУдаляем позицию %s\n' "$item_code"
curl -fsS -X DELETE -w 'HTTP %{http_code}\n' "$api/item/$item_code"

printf '\nСписок рецептов и состав после удаления\n'
curl -fsS -w '\n' "$api/recipe" "$api/recipe/$recipe_code"